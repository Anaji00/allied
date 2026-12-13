"""Take it and reply: claim a new quote request AND get a customer draft in one call. The draft waits for approval; nothing is sent."""
import hashlib
import threading
from typing import Any, Dict, Optional

from app.core.audit import audit_log
from app.services import actions
from app.services.coordination import rfqs


_lock = threading.Lock()                       # the owner check and the write are one step: two people taking at the same moment cannot both win


class Taken(ValueError):
    """Someone else already has it."""


def draft_version(to: Any, subject: str, body: str) -> str:
    return hashlib.sha256("\n".join([str(to), subject, body]).encode()).hexdigest()[:12]


def _waiting_draft(number: str, rid: Any = None, contact: str = "") -> Optional[Dict[str, Any]]:
    """The customer reply already waiting for approval on this request, if any (one request never stacks several, regardless of which path drafted it)."""
    import re

    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB
    from app.services import contact_book

    want_box = contact_book.mailbox(contact) if contact else ""
    num_pat = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(str(number)) + r"(?![A-Za-z0-9_-])", re.I) if number else None
    with SessionLocal() as db:
        for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING", AssistantActionDB.tool == "send_email").order_by(AssistantActionDB.created_at.desc()).limit(500):
            args = a.args or {}
            origin = args.get("_origin") or {}
            to_list = [x.strip() for x in str(args.get("to") or "").split(",") if x.strip()]
            origin_hit = str(args.get("_audience") or "") == "customer" and str(origin.get("kind") or "") == "rfq" and str(origin.get("ref") or "") in {str(number), str(rid)}
            same_customer_rfq = bool(want_box and num_pat and any(contact_book.mailbox(t) == want_box for t in to_list)
                                     and num_pat.search(" ".join([str(args.get("subject") or ""), str(args.get("body") or ""), str(a.summary or "")])))
            if origin_hit or same_customer_rfq:
                return {"action_id": a.id, "to": to_list, "subject": args.get("subject"), "body": str(args.get("body") or ""), "audience": "customer",
                        "status": "PENDING", "summary": a.summary}
    return None


def rfq(ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    with _lock:
        return _rfq(ref, user)


def _rfq(ref: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    me = (user.get("email") or "").strip()
    row = rfqs.get(ref)
    if str(row.get("status") or "").upper() in rfqs.CLOSED:
        raise Taken(f"{row['number']} is closed ({row.get('status')}). Reopen it first if it should be answered.")
    owner = (row.get("owner_email") or "").strip()
    if owner and owner.casefold() != me.casefold():
        raise Taken(f"{row['number']} already belongs to {owner}. Ask them or a manager to hand it over.")
    if not owner:
        row = rfqs.update(row["id"], {"owner_email": me}, user)
    number = row["number"]
    try:
        from app.services.coordination import notify as _alerts

        _alerts.resolve([f"rfq-new:{row['id']}:", f"rfq-ack:{row['id']}:", f"rfq-overdue:{row['id']}:", f"rfq-due:{row['id']}:"])      # it is claimed and being answered: its "new / overdue" alerts are resolved, not left shouting
    except Exception:  # noqa: BLE001 - an alert that cannot be closed never blocks the reply
        pass
    out: Dict[str, Any] = {"claimed": True, "rfq": number, "owner_email": me, "drafted": False}
    save = {"label": "Save the customer's address on this request", "method": "PATCH", "path": f"/api/v1/records/rfq/{row['id']}", "body": {"field": "contact_email", "text": ""}, "needs_input": ["text"], "role": "OPERATOR"}
    contact = (row.get("contact_email") or "").strip()
    if not contact:
        from app.services import contact_book as _cb

        reuse = _cb.saved_customer_address(row.get("customer"), row.get("id"))             # asked once: the address already saved for this customer is reused, and the answer says where it came from
        if reuse.get("email"):
            contact = reuse["email"]
            out["email_source"] = reuse["email_source"]
        elif reuse.get("suggestion"):
            out["address_suggestion"] = reuse["suggestion"]                                  # shown as a suggestion with its source, never used as the address
    else:
        out["email_source"] = "this_request"
    if not contact:
        out.update(needs_address=True, action=save, message=f"{number} is yours. No customer address is on file: add one, then draft the reply.")
        return out
    from app.services import contact_book

    if not contact_book.valid_address(contact):
        out.update(needs_address=True, action=save, message=f"{number} is yours. The address on the request is not one plain address ({contact[:60]}): fix it, then draft the reply.")
        return out
    if contact_book.mailbox(contact) in contact_book.vendor_addresses() or contact_book.is_vendor_name(row.get("customer")):
        out.update(needs_address=True, action=save, message=f"{number} is yours. The address or company on the request belongs to a vendor, so no customer reply is drafted to it: fix the address, then draft the reply.")
        return out
    waiting = _waiting_draft(number, row.get("id"), contact)
    name = (row.get("customer") or "").strip()
    greeting = f"Hello{(' ' + name) if name else ''},"
    body = (f"{greeting}\n\nThank you for your request ({number}). We have it and are working on your quote. "
            "If anything is missing, such as drawings or quantities, we will let you know.\n\nBest regards,\nAllied Welding Systems")
    subject = f"Your quote request {number}"
    if waiting and str(waiting.get("subject") or "").startswith("Received:"):
        from app.core.database import SessionLocal
        from app.models.db_models import AssistantActionDB
        from app.services.coordination import workdays

        with SessionLocal() as db:                                                  # the intake acknowledgement is set aside (cancelled) and a fresh draft goes through the same guards: never rewritten in place
            won = (db.query(AssistantActionDB).filter(AssistantActionDB.id == waiting["action_id"], AssistantActionDB.status == "PENDING")
                   .update({AssistantActionDB.status: "CANCELLED", AssistantActionDB.decided_at: workdays.now()}, synchronize_session=False))
            db.commit()
        if won == 1:
            waiting = None
    if waiting:
        out.update(waiting, claimed=True, drafted=True, already_drafted=True, draft_version=draft_version(waiting["to"], waiting["subject"] or "", waiting["body"]),
                   message="It is yours, and its reply is already waiting for approval. Nothing was sent.")
        out.pop("body", None)
        return out
    try:
        d = actions.email_draft("rfq", number, user, to=contact, subject=subject, body=body, audience="customer", include_summary=False)
    except actions.ActionError as exc:
        out.update(needs_address=True, message=f"{number} is yours, but the reply could not be drafted: {exc}")
        return out
    audit_log("RFQ_TAKE_AND_REPLY", "rfq", str(row["id"]), actor_email=me, actor_role=user.get("role", ""), detail=f"{number} taken; draft {d['action_id']}")
    out.update(d, claimed=True, drafted=True, draft_version=draft_version(d["to"], d["subject"], body),
               message="It is yours, and a reply is drafted for approval. Nothing was sent.")
    return out
