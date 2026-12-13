"""A short reply to a vendor, written from what Allied has on record (the dates on the vendor job), never from the model and never with a price.
The kind of the vendor's message comes from the reader (shipped, new_date, slipping, needs_info, photos, proforma) or, with no AI, from plain word rules.
The result is a DRAFT waiting for a person; it names no customer and no sales order number."""
import re
from datetime import date
from typing import Any, Dict, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import VendorJobDB

KINDS = ("shipped", "new_date", "slipping", "needs_info", "photos", "proforma", "chase", "other")        # "chase": they have not answered, so we ask again (chosen by a person; never worked out from a vendor's text)


class VendorReplyError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


_RULES = (
    ("proforma", re.compile(r"(?i)\bpro[- ]?forma\b|\bdeposit invoice\b|\bpayment (?:request|details)\b|\bwire\b|付款|形式发票|预付")),
    ("photos", re.compile(r"(?i)\bphotos?\b|\bpictures?\b|\bimages? attached\b|照片|图片|hình ảnh")),
    ("shipped", re.compile(r"(?i)\b(?:has|have|was|were|already)\s+shipped\b|\bshipped (?:out|today|yesterday)\b|\bsailed\b|已发货|已经发货")),
    ("slipping", re.compile(r"(?i)\bdelay(?:ed|s)?\b|\bpush(?:ed|ing)? (?:out|back)\b|\bwaiting (?:for|on)\b|\bpostpone|\bbehind schedule\b|\bnot ready\b|延迟|推迟|晚")),
    ("needs_info", re.compile(r"(?i)\bplease (?:confirm|send|provide|advise|clarify)\b|\bcan you (?:confirm|send|provide)\b|\bneed(?:s)? (?:your|the|a)\b|\bwhich\b[^?]{0,200}\?|\?\s*$|请确认|请提供")),
    ("new_date", re.compile(r"(?i)\bwill ship\b|\bship(?:s|ping)? (?:on|by|in)\b|\b(?:ready|ready to ship) (?:on|by)\b|\bETD\b|\bETA\b|\b\d{1,2}[/-]\d{1,2}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b")),
)


def classify(text: Any) -> str:
    """The kind of a vendor's message by plain word rules (the order of the rules matters: a proforma beats a date). 'other' when nothing fits."""
    t = str(text or "")[:5000]                                  # a long paste is read only as far as this
    for kind, pat in _RULES:
        if pat.search(t):
            return kind
    return "other"


def _has_figures(text: Any) -> bool:
    """True when the text holds an amount, percentage, payment terms, order number, long number or email: things that must not go to a vendor in a free-text question."""
    from app.services.ai.masking import Masker

    s = str(text or "")
    return Masker(customers=[], vendors=[]).mask(s) != s


def _plain_date(value: Any) -> Optional[str]:
    try:
        d = date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _job(db, job_id: int) -> VendorJobDB:
    j = db.get(VendorJobDB, int(job_id))
    if j is None:
        raise VendorReplyError(404, "There is no such vendor order.")
    return j


def _vendor_email(name: str) -> str:
    from app.services import master_vendors

    return master_vendors.email_for(name)


def compose(kind: str, job: Dict[str, Any], question: Optional[str] = None) -> Dict[str, str]:
    """Subject and body from the record. Only dates already on the vendor job are used; a missing fact is written as [TO CONFIRM] so a person fills it."""
    po = job.get("po_number") or ""
    ref = f"PO {po}" if po else "our order"
    promised = _plain_date(job.get("promised_on"))
    original = _plain_date(job.get("promised_original"))
    lines = ["Hello,", ""]
    if kind == "shipped":
        lines.append(f"Thank you for letting us know {ref} has shipped. Please send the shipping documents and tracking details when you have them.")
    elif kind == "new_date":
        lines.append(f"Thank you for the update on {ref}. We have your ship date as {promised or '[TO CONFIRM: the date]'}. Please tell us right away if that changes.")
    elif kind == "slipping":
        was = f" Our record shows {original} as the first date and {promised} as the current one." if (original and promised and original != promised) else (f" Our record shows {promised} as the current date." if promised else "")
        lines.append(f"Thank you for telling us about the delay on {ref}.{was} Please give us the date you can really ship, and tell us if anything from our side would help.")
    elif kind == "needs_info":
        q = " ".join(str(question or "").split())[:200]
        lines.append(f"Thank you for your question about {ref}." + (f' You asked: "{q}".' if q else ""))
        lines.append("[TO CONFIRM: our answer]")
    elif kind == "photos":
        lines.append(f"Thank you for the photos for {ref}. Our engineer will review them and we will come back to you.")
    elif kind == "proforma":
        lines.append(f"We received the proforma invoice for {ref}. Our office will review the terms and come back to you.")
    elif kind == "chase":
        have = f" Our record shows {promised} as the current ship date." if promised else ""
        lines.append(f"We have not heard back from you about {ref}.{have} Please reply with the date you can really ship, or tell us if anything is holding it up.")
    else:
        lines.append(f"Thank you for your message about {ref}. We will look at it and reply.")
    lines += ["", "Thank you,", "Allied Welding Systems"]
    return {"subject": f"Re: {ref}", "body": "\n".join(lines)}


def _use_actions(job_id: int, kind: str, vendor: str) -> list:
    """One call per suggestion: draft this message to the address the vendor list already has under a similar name. Nothing is saved to the list (adding the vendor stays a manager's preview and confirm)."""
    from app.services import master_vendors

    out = []
    for v in master_vendors.suggest(vendor):
        if v.get("email"):
            out.append({"label": f"Use {v['email']} ({v['vendor_name']})", "method": "POST", "path": "/api/v1/ai/vendor-reply-draft",
                        "body": {"vendor_job_id": job_id, "kind": kind, "use_vendor_id": v.get("vendor_id")}, "vendor_id": v.get("vendor_id"), "email": v["email"], "vendor_name": v["vendor_name"]})
    return out


def waiting_draft(job_id: int) -> Optional[Dict[str, Any]]:
    """A message to this vendor about this vendor order that is already waiting for approval, of ANY kind: a Chase made here (`_vendor_job_id`), the automatic "Ask <vendor> when PO N ships" follow-up (it names the
    vendor order in `_job_id` and carries `_po_date`), or any waiting vendor email whose subject or body names this order's PO number and goes to the order's vendor. One vendor order never stacks two."""
    import re

    from app.models.db_models import AssistantActionDB
    from app.services import contact_book

    with SessionLocal() as db:
        j = _job(db, job_id)
        po, vendor = str(j.po_number or "").strip(), j.vendor
        pats = re.compile(r"(?:\bP\.?\s?O\.?|purchase\s+order|\border)\s*(?:no\.?|number|num|#)?\s*[:#-]?\s*(?<![A-Za-z0-9_-])" + re.escape(po) + r"(?![A-Za-z0-9_-])", re.I) if po else None      # the number sits in a PO-number position, not as a quantity
        vend_box = contact_book.mailbox(_vendor_email(vendor) or _po_address(j.purchase_order_id, po, vendor) or "")
        from app.services import quote_ai

        vend_dom = vend_box.rpartition("@")[2] if vend_box else ""
        vend_words = {w for w in re.findall(r"[a-z0-9]{4,}", str(vendor or "").casefold()) if w not in {"inc", "ltd", "corp", "company", "limited", "incorporated"}}

        def to_vendor(to_box: set) -> bool:
            """Addressed to THIS vendor: its mailbox, or another mailbox at its own (non-free-mail) domain, or its name in the recipient's domain. A friend's address never counts."""
            for m in to_box:
                dom = m.rpartition("@")[2]
                if (vend_box and m == vend_box) or (vend_dom and vend_dom not in quote_ai._FREE_MAIL and (dom == vend_dom or dom.endswith("." + vend_dom))):
                    return True
                if dom not in quote_ai._FREE_MAIL and any(w in re.sub(r"[^a-z0-9]", "", dom.rpartition(".")[0]) for w in vend_words):
                    return True
            return False
        for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING", AssistantActionDB.tool == "send_email").order_by(AssistantActionDB.created_at.desc()).limit(500):
            args = a.args or {}
            named = str(args.get("_vendor_job_id")) == str(job_id) or (args.get("_po_date") is not None and str(args.get("_job_id")) == str(job_id))
            to_box = {contact_book.mailbox(x) for x in str(args.get("to") or "").replace(";", ",").split(",") if x.strip()}
            about_po = bool(pats and str(args.get("_audience") or "vendor") != "customer" and to_vendor(to_box)
                            and pats.search(" ".join([str(args.get("subject") or ""), str(args.get("body") or ""), str(a.summary or "")])))
            if named or about_po:
                return {"action_id": a.id, "to": args.get("to"), "subject": args.get("subject"), "summary": a.summary}
    return None


def draft(job_id: int, kind: Optional[str], reply_text: Optional[str], question: Optional[str], user: Dict[str, Any], use_vendor_id: Optional[str] = None) -> Dict[str, Any]:
    """Stage the reply as a draft for a person (nothing is sent). The kind is the reader's, or worked out from the vendor's text by rule."""
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    chosen = str(kind or "").strip().lower() or classify(reply_text)
    if chosen not in KINDS:
        raise VendorReplyError(422, "Say what kind of reply this is: " + ", ".join(KINDS) + ".")
    if question and _has_figures(question):
        raise VendorReplyError(422, "The question mentions an amount, a percentage or an order number. Leave those out: this goes to the vendor.")
    with SessionLocal() as db:
        j = _job(db, job_id)
        data = {"po_number": j.po_number, "promised_on": j.promised_on, "promised_original": j.promised_original, "vendor": j.vendor}
        po_id = j.purchase_order_id
    waiting = waiting_draft(job_id)
    if waiting:                                                                          # never a second message to the same vendor about the same order: point at the one that is waiting
        return {"drafted": False, "already_waiting": True, "action_id": waiting["action_id"], "draft_id": waiting["action_id"], "kind": chosen, "to": waiting["to"], "subject": waiting["subject"],
                "message": f"already waiting: {waiting['action_id']}. A message to this vendor about this order is already waiting for approval: send or dismiss that one.",
                "send": {"label": "Send it", "method": "POST", "path": f"/api/v1/chase/{waiting['action_id']}", "body": {"action": "send"}},
                "dismiss": {"label": "Dismiss", "method": "POST", "path": f"/api/v1/chase/{waiting['action_id']}", "body": {"action": "dismiss"}}}
    to = _vendor_email(data["vendor"])
    source = "vendor_list" if to else None
    if not to and use_vendor_id:                                                          # the person picked "Use <address> (<listed name>)": only one of the list's own suggestions for this vendor can be picked
        from app.services import master_vendors

        pick = next((v for v in master_vendors.suggest(data["vendor"]) if str(v.get("vendor_id")) == str(use_vendor_id) and v.get("email")), None)
        if pick is None:
            raise VendorReplyError(422, "That is not one of the vendor list's suggestions for this vendor.")
        to, source = str(pick["email"]).strip(), f"vendor_list (listed as {pick['vendor_name']})"
    if not to:
        to = _po_address(po_id, data["po_number"], data["vendor"])             # the address typed on the purchase order: a draft recipient only, the vendor list is never changed
        source = "purchase_order" if to else None
    if not to:
        from app.services import master_vendors

        # Not an error: the screen shows an address box (and a picker when the master list holds a similar name). Nothing is drafted until an address is on file.
        row = master_vendors.get(data["vendor"])
        vid = (row or {}).get("vendor_id") or None                                          # the master-list id: the address is saved with PATCH /records/vendor/{vendor_id} field email (a manager)
        can_save = bool(vid) and str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
        manager = str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
        from app.services import vendor_list_add

        if vid:                                                                              # listed, but no address: a manager types it into the vendor's record
            action = {"label": f"Add an address for {data['vendor']}", "method": "PATCH", "path": f"/api/v1/records/vendor/{vid}", "body": {"field": "email", "text": ""}, "needs_input": ["text"]} if manager else None
        else:                                                                                # not on the list at all: a manager adds the vendor with its address (preview, then confirm)
            action = {"label": f"Add {data['vendor']} to the vendor list", "method": "POST", "path": "/api/v1/vendor-list/add",
                      "body": {"name": data["vendor"], "email": "", "vendor_job_id": job_id, "kind": chosen}, "needs_input": ["email"]} if manager else None
        ask = None if manager else {"label": "Ask a manager to add the vendor", "who": vendor_list_add.who_can_add(), "text": f"Only a manager can add a vendor to the vendor list. Ask {vendor_list_add.who_can_add()}."}
        return {"drafted": False, "needs_address": True, "action": action, "ask_a_manager": ask, "vendor": data["vendor"], "vendor_id": vid, "can_save": can_save, "vendor_job_id": job_id, "kind": chosen, "use_actions": _use_actions(job_id, chosen, data["vendor"]), "suggestions": master_vendors.suggest(data["vendor"]),
                "message": "There is no email address for this vendor in the vendor list. Add one (or pick the vendor it is listed under) and ask again. Nothing was drafted."}
    mail = compose(chosen, data, question)
    action = agent._propose(TOOLS["send_email"], {"to": to, "subject": mail["subject"], "body": mail["body"], "_audience": "vendor", "_vendor_job_id": job_id}, user)      # the vendor order it is about: the Chase list shows that row as Drafted
    audit_log(action="VENDOR_REPLY_DRAFTED", resource_type="VENDOR_JOB", resource_id=str(job_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=chosen)
    return {"drafted": True, "address_source": source, "action_id": action["id"], "kind": chosen, "to": to, "contacts": _master_contacts(data["vendor"]), "subject": mail["subject"], "message": "Draft saved for approval. Nothing was sent."}


def _master_contacts(vendor):
    from app.services import master_vendors

    return master_vendors.contacts(vendor)


def _po_address(po_id: Any, po_number: Any, vendor: str) -> str:
    """The vendor address saved on this order's purchase order (or, failing that, on another purchase order to the same vendor), as ONE plain address, else "". Read only."""
    from app.models.db_models import PurchaseOrderDB
    from app.services import master_vendors

    with SessionLocal() as db:
        q = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.vendor_email.isnot(None), PurchaseOrderDB.status != "CANCELLED").order_by(PurchaseOrderDB.id.desc())
        rows = list(q.limit(300))
    pick = [r for r in rows if po_id and r.id == po_id] or [r for r in rows if po_number and r.po_number == str(po_number)] or [r for r in rows if r.vendor and vendor and r.vendor.strip().casefold() == vendor.strip().casefold()]
    for r in pick:
        a = master_vendors.plain_address(r.vendor_email)
        if a:
            return a
    return ""
