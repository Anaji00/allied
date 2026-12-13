"""why_is_this_blocked: two plain sentences on why the next step of a record is not available, and the one action that clears it. A read: it changes nothing.
It uses the same facts the screens show: a job's waiting list, its stage reasons, `next_steps` with `locked_reason`, and the row rules' `next_action`."""
import re
from typing import Any, Dict, List

from app.core import money_view
from app.services import row_rules
from app.services.assistant import screen
from app.services.assistant.tools import Tool, _s, add_card

_KINDS = ("job", "rfq", "po", "vendor_job", "shipment", "order", "lead")
_ALIASES = {"project": "job", "quote": "rfq", "purchase_order": "po", "vendor": "vendor_job", "freight": "shipment", "sales_order": "order"}
_WHERE = {"job": "the job page", "rfq": "the quote request page", "po": "the purchase order page", "vendor_job": "the Chase page", "shipment": "the shipping page",
          "order": "the order page", "lead": "the leads page"}
_MONEY = re.compile(r"[$€£¥]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:usd|cad|cny|eur|rmb|dollars?)\b", re.I)


def _kind(args: Dict[str, Any]) -> str:
    k = str(args.get("kind") or "").strip().lower().replace(" ", "_").replace("-", "_")
    k = _ALIASES.get(k, k)
    if k in _KINDS:
        return k
    ctx = screen.current()
    if ctx and ctx["kind"] in _KINDS:
        return ctx["kind"]
    raise ValueError("Which record? Say a job, quote request, purchase order, vendor job, shipment, order or lead, with its reference, or open it and ask again.")


def _plain(text: Any, user: Dict[str, Any]) -> str:
    """One line of someone's words, with a figure taken out for a role that may not see money."""
    out = " ".join(str(text or "").split()).rstrip(".")
    return out if money_view.sees_po_money(user) else _MONEY.sub("[amount hidden]", out)


def _job(ref: str, user: Dict[str, Any]) -> tuple:
    from app.services import job_actions
    from app.services.assistant import board_tools
    from app.services.coordination import jobs

    staff = str(user.get("role") or "").upper() in ("OPERATOR", "MANAGER", "ADMIN")
    j = jobs.get(board_tools._job_ref(ref), staff=staff)
    job_actions.decorate(j, user)
    cause = ""
    stage = next((s for s in j.get("stages") or [] if s.get("blocked_reason")), None)
    if stage:
        cause = stage["blocked_reason"]
    elif j.get("waiting"):
        w = j["waiting"][0]
        cause = f"Waiting on {w.get('who') or 'someone'}: {w.get('what')}"
    return j["ref"], cause, j.get("next_action")


def _row(kind: str, ref: str, user: Dict[str, Any]) -> tuple:
    from app.services import records

    if kind in ("rfq", "po", "shipment", "order"):
        row = records._read(kind, ref)
        return str(ref), "", row_rules.next_action(kind, row, user)
    if kind == "vendor_job":
        from app.services.coordination import vendors

        rows = [r for r in vendors.overview()["jobs"] if str(r.get("id")) == ref or str(r.get("po_number") or "").lower() == ref.lower()]
        if len(rows) != 1:
            raise LookupError(f"No single vendor job matches '{ref[:30]}'. Give its number.")
        return ref, "", row_rules.next_action("vendor_job", rows[0], user)
    from app.core.database import SessionLocal
    from app.models.db_models import LeadDB

    with SessionLocal() as db:
        lead = db.get(LeadDB, int(ref)) if ref.isdigit() else None
        if lead is None:
            raise LookupError(f"No lead matches '{ref[:30]}'. Give its number.")
        row = {"id": lead.id, "status": lead.status}
    return ref, "", row_rules.next_action("lead", row, user)


def why_is_this_blocked(args: Dict[str, Any], user: Dict[str, Any]) -> str:
    kind = _kind(args)
    ref = str(args.get("ref") or "").strip() or screen.default_ref(kind)
    if not ref:
        raise ValueError(f"Which {kind.replace('_', ' ')}? Give its reference, or open it and ask again.")
    shown, cause, na = _job(ref, user) if kind == "job" else _row(kind, ref, user)
    label = kind.replace("_", " ")
    if not na:
        return f"Nothing is blocking {label} {shown}: there is no open step on it. Source: {_WHERE[kind]}."
    cause = _plain(cause or na.get("why") or "", user)
    locked = na.get("locked_reason")
    step = na.get("label") or "the next step"
    if locked:
        who = "a manager" if "manager" in str(locked).lower() else "someone with access"
        second = f"The step that clears it is '{step}', and you cannot do it: {_plain(locked, user)}. Ask {who}, or open {_WHERE[kind]}."
    else:
        second = f"The step that clears it is '{step}', and you can do it now."
        if (na.get("method") or "").upper() in ("POST", "PATCH", "PUT"):
            second += " It only makes a draft or records what a person did; it sends nothing."
    buttons: List[Dict[str, Any]] = [{"label": step[:40], "action": "open", "href": na.get("path")}] if na.get("path") else []
    add_card("info", f"Why {label} {shown} is blocked", f"{cause}. {second}", buttons, locked=bool(locked), next_action=step)
    return f"{cause}. {second} Source: {_WHERE[kind]}."


TOOLS: List[Tool] = [
    Tool("why_is_this_blocked",
         "Explain in two plain sentences why the next step of a job, quote request (RFQ), purchase order, vendor job, shipment, order or lead is not available (waiting on a deposit, "
         "design not approved, PO not marked sent, locked for this role) and the one action that clears it. With no reference it uses the record on the person's screen. Read only.",
         {"kind": _s("job, rfq, po, vendor_job, shipment, order or lead; blank = the record on screen"), "ref": _s("Its reference; blank = the record on screen")}, why_is_this_blocked),
]
