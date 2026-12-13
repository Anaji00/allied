"""The "Draft a reply" button's inline tools. All server-side: the prompts, the masking and the outbound guard never reach the screen.

  rewrite(text, op, audience, job)      shorter | friendlier | formal | spelling. The only one that asks the AI (the free Groq engine, through get_provider(), which masks names and figures first).
  add_status(text, job|order_ref)       a customer-safe status sentence from the same facts as /status/customer (status word, stage, next date). Rules only: no vendor, no price, no AI.
  ask_missing(text, job|rfq_id)         questions for what the request does not say yet (dimensions, quantity, material, deadline, drawing). Rules only.
  draft(source, id)                     a DRAFT saved through the existing paths (mail reply, RFQ email draft, vendor reply draft). Never rewrites a draft in place.

Every text that comes back has been through the outbound guard: a customer text never names a vendor or our sales order number, a vendor or forwarder text never names the customer, and no line
may start like a spreadsheet formula. A refusal is a plain sentence (AiReplyError 422). Nothing here sends anything."""
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from app.core import money_view
from app.core.logging import logger

OPS = ("shorter", "friendlier", "formal", "spelling")
AUDIENCES = ("customer", "vendor", "forwarder", "internal")
MAX_CHARS = 8000


class AiReplyError(Exception):
    """A plain sentence and the status it answers with (422 refused or unusable, 404 not found, 429 busy)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# The guard every result passes
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
_FORMULA = re.compile(r"(?m)^[ \t]*(?:[=@]|[+\-](?=[A-Za-z(@$\[|\\])|[+\-]\d[\d.]*[+*/\-]\S|[+\-]\S*[|!])")
_MONEY = re.compile(r"[$€£¥]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:usd|cad|cny|eur|rmb|dollars?)\b|\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b|\b\d+\.\d{2}\b", re.I)


def guard_problems(text: str, audience: str, job_id: Optional[int] = None) -> List[str]:
    """The plain sentences that stop this text: a formula-looking line, and by audience the names that must not appear. [] when it may be shown."""
    from app.services import outbound_guard

    out: List[str] = []
    if _FORMULA.search(text):
        out.append("A line starts with = + - or @ right against a word or bracket, which a spreadsheet can run as a formula. Add a space or reword that line.")
    if audience == "customer":
        out += outbound_guard.vendor_problems({"to": "buyer@guard-check.example", "subject": "", "body": text})
        if outbound_guard._SO.search(text):
            out.append("This carries Allied's own sales order number, which nobody outside Allied may see. Take it out.")
    elif audience in outbound_guard.VENDOR_SIDE:
        out += outbound_guard.problems({"_audience": audience, "to": "", "subject": "", "body": text, "_job_id": job_id})
    return out


def _refuse_if_blocked(text: str, audience: str, job_id: Optional[int]) -> None:
    found = guard_problems(text, audience, job_id)
    if found:
        raise AiReplyError(422, " ".join(found))


def _guard_ok(audience: str) -> Dict[str, Any]:
    checked = ["no spreadsheet formulas"] + {"customer": ["no vendor names", "no sales order number"], "vendor": ["no customer names"], "forwarder": ["no customer names"]}.get(audience, [])
    return {"ok": True, "checked": checked}


def _clean_input(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        raise AiReplyError(422, "Send the text you want worked on ({text: \"...\"}).")
    if len(text) > MAX_CHARS:
        raise AiReplyError(422, f"That text is longer than {MAX_CHARS:,} characters. Use a shorter part of it.")
    return text.replace("\r\n", "\n").replace("\x00", "")


def _audience(value: Any, default: str = "customer") -> str:
    aud = str(value or default).strip().lower()
    if aud not in AUDIENCES:
        raise AiReplyError(422, "Say who it is for: " + ", ".join(AUDIENCES) + ".")
    return aud


def _job_id(job: Any) -> Optional[int]:
    if job in (None, ""):
        return None
    from app.services.coordination import jobs

    try:
        return int(jobs.get(str(job), staff=True)["id"])
    except (LookupError, ValueError, jobs.JobError):
        raise AiReplyError(404, "There is no such job.")


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# 1. rewrite
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
_LIMIT = 30                                  # AI rewrites per person per minute: the free engine has its own small allowance, and one person pressing buttons must not use it all
_seen: Dict[str, Deque[float]] = defaultdict(deque)
_lock = threading.Lock()

_OP_WORDS = {
    "shorter": "Make it shorter: keep the same meaning and every fact, and drop filler.",
    "friendlier": "Make the tone warmer and friendlier, still professional. Do not add promises or facts.",
    "formal": "Make the tone formal and businesslike. Do not add promises or facts.",
    "spelling": "Fix spelling, grammar and punctuation ONLY. Change nothing else: not the wording, the tone or the length.",
}
_AUD_WORDS = {
    "customer": "It goes to a customer: never name a vendor or supplier, never mention a sales order number, never add a price.",
    "vendor": "It goes to a vendor: never name or hint at the end customer, never add a price.",
    "forwarder": "It goes to a freight forwarder: never name or hint at the end customer, never add a price.",
    "internal": "It stays inside Allied.",
}


def _busy(user: Dict[str, Any]) -> None:
    who, now = str(user.get("email") or "?").lower(), time.monotonic()
    with _lock:
        q = _seen[who]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= _LIMIT:
            raise AiReplyError(429, "That is a lot of rewrites in a minute. Wait a few seconds and try again.")
        q.append(now)


def _tidy(out: str) -> str:
    """The model's reply as the text only: no code fence, no "Here is the rewritten email:" lead-in, no wrapping quotes."""
    s = (out or "").strip()
    s = re.sub(r"^```[a-z]*\n|\n```$", "", s).strip()
    s = re.sub(r"(?i)^(?:here(?:'s| is)[^\n:]{0,60}:|rewritten[^\n:]{0,30}:|sure[^\n:]{0,40}:)\s*\n+", "", s).strip()
    if len(s) > 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def rewrite(text: Any, op: Any, audience: Any, job: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.ai.providers import AIRateLimitedError, AIUnavailableError, get_provider

    body = _clean_input(text)
    op = str(op or "").strip().lower()
    if op not in OPS:
        raise AiReplyError(422, "Say what to do with it: " + ", ".join(OPS) + ".")
    aud = _audience(audience)
    job_id = _job_id(job)
    _refuse_if_blocked(body, aud, job_id)                            # a text that already breaks the rules is refused before any AI sees it: the person fixes it first
    _busy(user)
    system = ("You edit one email for Allied Welding Systems, a US supplier of wear parts. " + _OP_WORDS[op] + " " + _AUD_WORDS[aud] +
              " Keep every name, number, date, part number and reference exactly as written and add none. Reply with the edited email text only: no preface, no notes, no quotes.")
    try:
        edited = _tidy(get_provider().text(system, body))
    except AIRateLimitedError:
        raise AiReplyError(429, "The AI is busy for a moment. Try again in a few seconds.")
    except AIUnavailableError as exc:
        logger.info(f"Rewrite without AI: {exc}")
        return {"text": body, "changed": False, "ai": False, "op": op, "audience": aud, "guard": _guard_ok(aud),
                "note": "The AI is not available right now, so your text is unchanged. You can still edit it by hand."}
    if not edited:
        raise AiReplyError(422, "The AI sent back nothing usable. Your text was not changed.")
    if len(edited) > MAX_CHARS * 2:
        raise AiReplyError(422, "The AI's answer was too long to use. Your text was not changed.")
    if not money_view.sees_po_money(user) and set(_MONEY.findall(edited)) - set(_MONEY.findall(body)):
        raise AiReplyError(422, "The rewrite added an amount that was not in your text, so it was not used. Try again, or edit by hand.")
    _refuse_if_blocked(edited, aud, job_id)                          # the rewrite itself is checked, not only what went in
    return {"text": edited, "changed": edited != body, "ai": True, "op": op, "audience": aud, "guard": _guard_ok(aud),
            "note": "Written by the AI from your text. Read it before you send it."}


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# 2. add a status sentence
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
_GREETING = re.compile(r"(?i)^\s*(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening))\b")
_STATUS_LINE = "Update on your order"
_STAGE_WORDS = {"Order received": "we have your order and are arranging it", "With the vendor": "it is being made", "Shipped": "it has shipped and is on its way"}


def _plain_date(value: Any) -> str:
    from datetime import date

    try:
        d = date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return ""
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _order_match(ref: str) -> Dict[str, Any]:
    from app.services import leader_pages

    found = [m for m in leader_pages.status_lookup(ref, 10)["matches"] if m.get("kind") == "order"]
    exact = [m for m in found if ref.strip().casefold() in (str(m.get("sales_order_number") or "").casefold(), str(m.get("customer_po_number") or "").casefold())]
    pick = exact or found
    if not pick:
        raise AiReplyError(404, "No order matches that. Give the customer's PO number or our order number.")
    if len(pick) > 1:
        raise AiReplyError(422, "More than one order matches. Give the customer's PO number: " + ", ".join(str(m.get("customer_po_number")) for m in pick[:4]) + ".")
    return pick[0]


def status_sentence(order: Dict[str, Any]) -> str:
    """One customer-safe sentence from the order's status word, stage and next date. Never the vendor, the sales order number or any price."""
    po = f" (your PO {order['customer_po_number']})" if order.get("customer_po_number") else ""
    word = str(order.get("status_word") or "").strip().lower()
    stage = _STAGE_WORDS.get(str(order.get("stage") or ""), "we are working on it")
    when = _plain_date(order.get("next_date"))
    label = str(order.get("next_date_label") or "")
    tail = (f"{'Shipped' if label == 'Shipped' else 'Expected'}: {when}." if when else "We do not have a firm date yet and will tell you as soon as we do.")
    return f"{_STATUS_LINE}{po}: " + (f"status is {word}; " if word else "") + f"{stage}. {tail}"


def _insert_after_greeting(text: str, sentence: str) -> str:
    kept = [ln for ln in text.split("\n") if not ln.lstrip().startswith(_STATUS_LINE)]          # asked twice: the old sentence is replaced, never doubled
    lines: List[str] = []
    for ln in kept:                                                                              # and the blank lines it leaves behind are folded into one
        if ln.strip() or (lines and lines[-1].strip()):
            lines.append(ln)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and _GREETING.match(lines[0]):
        rest = lines[1:]
        while rest and not rest[0].strip():
            rest.pop(0)
        return "\n".join([lines[0], "", sentence] + ([""] + rest if rest else []))
    return "\n".join([sentence] + ([""] + lines if lines else []))


def add_status(text: Any, job: Any, order_ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    body = _clean_input(text)
    if not (job or order_ref):
        raise AiReplyError(422, "Say which order or job this is about (order_ref or job).")
    if order_ref:
        order = _order_match(str(order_ref))
        sentence = status_sentence(order)
    else:
        from app.services.coordination import jobs

        try:
            j = jobs.get(str(job), staff=True)
        except (LookupError, jobs.JobError):
            raise AiReplyError(404, "There is no such job.")
        so = str((j.get("sales_order") or {}).get("number") or "")
        if so:
            sentence = status_sentence(_order_match(so))
        else:
            sentence = f"{_STATUS_LINE}: it is at the stage '{j.get('stage_word') or 'in progress'}'. We will tell you as soon as there is a firm date."
    result = _insert_after_greeting(body, sentence)
    _refuse_if_blocked(result, "customer", None)                     # the customer text as a whole: if the person's own words name a vendor, say so
    return {"text": result, "sentence": sentence, "ai": False, "guard": _guard_ok("customer"), "note": "Built from the order's own status. Check the date before you send it."}


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# 3. ask for what is missing
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
_FIELDS = (
    ("dimensions", "What are the dimensions (length, width and thickness, or diameter)?",
     re.compile(r"\d\s*(?:mm|cm|inch|inches|in\b|ft\b|feet|\"|×)|\d\s*x\s*\d|dimension|thickness|diameter|\bOD\b|\bID\b", re.I)),
    ("quantity", "How many pieces do you need?", re.compile(r"\b\d+\s*(?:pcs|pieces|units|ea\b|each|sets|plates|tiles|lengths|pc\b)|\bqty\b|\bquantity\b", re.I)),
    ("material", "What material or wear grade is it (for example AR400, ceramic-lined, chrome carbide)?",
     re.compile(r"\bAR\s?-?\d{3}\b|hardox|steel|ceramic|chrom|carbide|bimetal|cast iron|alloy|rubber|polyurethane|material|grade|overlay|stainless|\ba36\b|\bbhn\b", re.I)),
    ("deadline", "When do you need them by?",
     re.compile(r"\b(?:by|before|due|deadline|asap|urgent|rush|within|no later than)\b|\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b|\bweeks?\b|\bmonths?\b|\btoday\b|\btomorrow\b", re.I)),
    ("drawing", "Do you have a drawing or a photo you can send?", re.compile(r"drawing|\bdwg\b|\bpdf\b|attach|photo|picture|sketch|sample", re.I)),
)
_CLOSING = re.compile(r"(?im)^\s*(?:thanks|thank you|best regards|kind regards|regards|sincerely|best|cheers)\b")


def _flat(value: Any, out: Optional[List[str]] = None) -> List[str]:
    out = [] if out is None else out
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k in ("quantity", "qty") and isinstance(v, (int, float)) and v > 0:
                out.append(f"{int(v)} pcs")
            else:
                _flat(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _flat(v, out)
    return out


def _known_text(job: Any, rfq_id: Any) -> str:
    from app.services.coordination import jobs, rfqs

    parts: List[str] = []
    try:
        if rfq_id not in (None, ""):
            parts += _flat(rfqs.get(rfq_id if isinstance(rfq_id, int) else str(rfq_id)))
        if job not in (None, ""):
            j = jobs.get(str(job), staff=True)
            number = (j.get("rfq") or {}).get("number")
            parts += _flat({k: j.get(k) for k in ("title",)})
            if number:
                parts += _flat(rfqs.get(number))
    except LookupError:
        raise AiReplyError(404, "There is no such request or job.")
    except jobs.JobError:
        raise AiReplyError(404, "There is no such job.")
    return "\n".join(parts)


def ask_missing(text: Any, job: Any, rfq_id: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    body = _clean_input(text)
    if job in (None, "") and rfq_id in (None, ""):
        raise AiReplyError(422, "Say which request or job this is about (rfq_id or job).")
    known = _known_text(job, rfq_id) + "\n" + body
    missing = [(key, question) for key, question, pattern in _FIELDS if not pattern.search(known)]
    if not missing:
        return {"text": body, "missing": [], "ai": False, "guard": _guard_ok("customer"), "note": "Nothing seems to be missing: the request already gives dimensions, quantity, material, a date and a drawing."}
    block = "To quote this accurately, could you tell us:\n" + "\n".join(f"- {q}" for _k, q in missing)
    lines = body.split("\n")
    close = next((i for i, ln in enumerate(lines) if _CLOSING.match(ln)), None)
    if close is None:
        result = body.rstrip() + "\n\n" + block
    else:
        result = "\n".join(lines[:close]).rstrip() + "\n\n" + block + "\n\n" + "\n".join(lines[close:])
    _refuse_if_blocked(result, "customer", None)
    return {"text": result, "missing": [k for k, _q in missing], "ai": False, "guard": _guard_ok("customer"), "note": "Questions for what the request does not say yet. Delete any you already know."}


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# 4. a reply, saved as a draft
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _saved(action_id: Optional[str], note: str, **extra: Any) -> Dict[str, Any]:
    """The draft as it was saved (to, subject, body), read back from the waiting action: what the person will see when they open it."""
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB

    out: Dict[str, Any] = {"drafted": bool(action_id), "action_id": action_id, "note": note, **extra}
    if action_id:
        with SessionLocal() as db:
            row = db.get(AssistantActionDB, action_id)
            args = dict(row.args or {}) if row else {}
        out.update({"to": args.get("to", extra.get("to", "")), "subject": args.get("subject", ""), "body": args.get("body", ""), "version": None})
        if row is not None:
            from app.services.assistant import agent

            with SessionLocal() as db:
                out["version"] = agent.draft_version(db.get(AssistantActionDB, action_id))
    out["guard"] = _guard_ok("vendor" if extra.get("audience") == "vendor" else "customer")
    return out


def draft(source: Any, ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    src = str(source or "").strip().lower()
    if src not in ("email", "rfq", "vendor_job"):
        raise AiReplyError(422, "Say what to reply to: email, rfq or vendor_job.")
    if ref in (None, "") or isinstance(ref, bool):
        raise AiReplyError(422, "Say which one (id).")
    if src == "email":
        return _draft_email(ref, user)
    if src == "rfq":
        return _draft_rfq(ref, user)
    return _draft_vendor_job(ref, user)


def _draft_email(ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import actions, mail_reply

    try:
        mail_id = int(ref)
    except (TypeError, ValueError):
        raise AiReplyError(422, "Say which email (its number).")
    try:
        made = mail_reply.draft_reply(mail_id, user, use_ai=False)           # the existing path: ready-made rule replies; never rewrites a draft in place
        if made.get("action_id"):
            return _saved(made["action_id"], made.get("note") or "Draft saved for approval. Nothing was sent.", source=made.get("source"), audience="customer")
        sender, subject = made.get("to") or "", made.get("subject") or ""
        if made.get("note", "").startswith("No draft was made") or "do-not-contact" in made.get("note", "").lower():
            return {"drafted": False, "action_id": None, "to": sender, "subject": subject, "body": "", "note": made.get("note"), "guard": _guard_ok("customer")}
        body = "Hello,\n\nThank you for your email. We have it and will come back to you shortly.\n\nBest regards,\nAllied Welding Systems"
        out = actions.free_email_draft(user, sender, subject, body, audience="customer")
        return _saved(out.get("action_id"), "No ready-made reply fits this email, so this is a short acknowledgement. Write the rest yourself before you send it.", source="template", audience="customer")
    except mail_reply.ReplyError as exc:
        raise AiReplyError(exc.status, exc.message)
    except ValueError as exc:                                               # the outbound guard or an address problem: its own sentence
        raise AiReplyError(422, str(exc) or "That draft was refused.")


def _draft_rfq(ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import actions
    from app.services.coordination import rfqs

    try:
        r = rfqs.get(ref if isinstance(ref, int) else str(ref))
    except LookupError:
        raise AiReplyError(404, "There is no such request for quote.")
    greeting = "Hello,\n\nThank you for your request for quote" + (f" {r['number']}" if r.get("number") else "") + ". We have it and are looking at it now."
    body = greeting + "\n\nBest regards,\nAllied Welding Systems"
    asked = ask_missing(body, None, r["number"], user)                       # the same questions as the inline tool: only for what the request does not say
    from app.services import contact_book

    if (r.get("contact_email") or "").strip():
        source = "this_request"
    else:
        source = contact_book.saved_customer_address(r.get("customer"), r.get("id")).get("email_source")      # asked once: the customer's saved address is reused
    try:
        out = actions.email_draft("rfq", r["number"], user, subject=f"Your request for quote {r['number']}", body=asked["text"], audience="customer", include_summary=False)
    except actions.ActionError as exc:
        raise AiReplyError(422, str(exc))
    return _saved(out.get("action_id"), "Draft saved for approval. Nothing was sent. " + ("It asks for: " + ", ".join(asked["missing"]) + "." if asked["missing"] else ""), source="rfq", audience="customer", email_source=source, missing=asked["missing"])


def _draft_vendor_job(ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import ai_vendor_reply

    try:
        job_id = int(ref)
    except (TypeError, ValueError):
        raise AiReplyError(422, "Say which vendor order (its number).")
    try:
        out = ai_vendor_reply.draft(job_id, "chase", None, None, user)       # the existing vendor reply: from the dates on record, no price, no customer
    except ai_vendor_reply.VendorReplyError as exc:
        raise AiReplyError(exc.status, exc.message)
    except ValueError as exc:
        raise AiReplyError(422, str(exc) or "That draft was refused.")
    if out.get("already_waiting"):
        return {"drafted": False, "already_waiting": True, "action_id": out["action_id"], "note": out.get("message"), "guard": _guard_ok("vendor")}
    if not out.get("drafted"):
        return {"drafted": False, "action_id": None, "needs_address": True, "action": out.get("action"), "ask_a_manager": out.get("ask_a_manager"), "note": out.get("message"), "guard": _guard_ok("vendor")}
    return _saved(out["action_id"], out.get("message") or "Draft saved for approval. Nothing was sent.", source="vendor_job", audience="vendor")
