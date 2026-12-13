"""Karissa's follow-ups after a delivery: proof of delivery, the freight invoice, and then the destination inland freight. A list of what is waiting and a draft email for each chase. Read only; drafts wait for a person.

A shipment appears once it is DELIVERED and its freight has not been closed. It is waiting for the first thing in this order that is not on file:
  1. proof of delivery   (a file attached to the shipment named like "proof of delivery", "POD", "delivery receipt", "signed BOL")
  2. the freight invoice (a file attached to the shipment with "invoice" in its name)
  3. then it is READY: Karissa adds the destination inland freight to the sales order and prepares the invoice (freight_close.py stages that; nothing is written to Sage).
This is a name check on attached files, not a reading of them. The chase email names only the reference, container and PO: no customer, no prices."""
import re
from datetime import date
from typing import Any, Dict, List, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import ItemFileDB, ShipmentDB, ShipmentEventDB, ShipmentPipelineDB

_POD = re.compile(r"(?i)(?<![a-z0-9])(?:proof[\s_-]*of[\s_-]*delivery|pod|delivery[\s_-]*(?:receipt|confirmation|proof)|signed[\s_-]*(?:bol|b/l|bill[\s_-]*of[\s_-]*lading))(?![a-z0-9])")
_INVOICE = re.compile(r"(?i)(?<![a-z0-9])(?:freight[\s_-]*invoice|forwarder[\s_-]*invoice|invoice|inv)(?![a-z0-9])")
KINDS = {"pod": "proof of delivery", "freight_invoice": "freight invoice"}


class FollowUpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _refs(s: ShipmentDB) -> set:
    return {str(s.id)} | ({str(s.reference)} if s.reference else set())


_ADDRESS = re.compile(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}")


def _plain_address(addr: Any) -> bool:
    """One plain address: no spaces, commas or brackets, at most 254 characters in all and 64 before the @ (the mail standard's limits)."""
    a = str(addr or "")
    return bool(_ADDRESS.fullmatch(a)) and len(a) <= 254 and len(a.split("@", 1)[0]) <= 64


def _forwarder_found(db) -> Dict[frozenset, set]:
    """Whole company name -> every contact email on file for it in the vendor contacts list."""
    from app.models.db_models import VendorContactDB
    from app.services.quote_sheet import _toks

    found: Dict[frozenset, set] = {}
    for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(5000):
        k = _toks(c.company)
        if k and "@" in (c.email or ""):
            found.setdefault(k, set()).add(c.email.strip().lower())
    return found


def _forwarder_emails(db) -> Dict[frozenset, Optional[str]]:
    """Whole company name -> the one contact email for it in the vendor contacts list; a name with two different emails is left blank rather than guessed."""
    return {k: (next(iter(v)) if len(v) == 1 else None) for k, v in _forwarder_found(db).items()}


def email_missing_note(forwarder: Optional[str], found: Dict[frozenset, set]) -> Optional[str]:
    """Why the draft cannot fill in the forwarder's address, in plain words (None when it can)."""
    from app.services.quote_sheet import _toks

    if not (forwarder or "").strip():
        return "This shipment has no forwarder named. Add the forwarder on the shipment, then add their email under the vendor contacts."
    emails = found.get(_toks(forwarder))
    if not emails:
        return f"There is no email on file for {forwarder.strip()}. Add a contact with an email for that company under the vendor contacts, or type the address on the draft."
    if len(emails) > 1:
        return f"There is more than one different email on file for {forwarder.strip()}, so none was chosen. Pick the right one on the draft, or remove the extra contact."
    return None


def listing() -> Dict[str, Any]:
    from app.services import customer_invoicing
    from app.services.coordination import notify
    from app.services.quote_sheet import _toks

    today = notify.today()
    items: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        found = _forwarder_found(db)
        emails = {k: (next(iter(v)) if len(v) == 1 else None) for k, v in found.items()}
        for s in db.query(ShipmentDB).filter(ShipmentDB.status == "DELIVERED").order_by(ShipmentDB.id).all():
            p = db.get(ShipmentPipelineDB, s.id)
            if p is not None and p.freight_populated_at is not None:
                continue                                                                         # closed: the inland freight is on the sales order
            names = [f.filename or "" for f in db.query(ItemFileDB).filter(ItemFileDB.deleted_at.is_(None), ItemFileDB.item_type == "shipment", ItemFileDB.item_ref.in_(_refs(s))).all()]
            has_pod = any(_POD.search(n) for n in names)
            has_inv = any(_INVOICE.search(n) for n in names)
            step = "chase_pod" if not has_pod else "chase_freight_invoice" if not has_inv else "add_inland_freight"
            ev = db.query(ShipmentEventDB).filter(ShipmentEventDB.shipment_id == s.id, ShipmentEventDB.status == "DELIVERED").order_by(ShipmentEventDB.at.desc()).first()
            at = (ev.at if ev is not None and ev.at else s.last_update_at)
            from app.services.coordination.ball import _local_date

            day_s = _local_date(at) if at else None                                              # the business's own calendar day
            day = date.fromisoformat(day_s) if day_s else None
            items.append({"shipment_id": s.id, "reference": s.reference, "container_no": s.container_no, "forwarder": s.forwarder, "forwarder_email": emails.get(_toks(s.forwarder)) if s.forwarder else None, "forwarder_email_note": email_missing_note(s.forwarder, found), "origin": s.origin, "destination": s.destination, "delivered_on": day.isoformat() if day else None,
                          "days_since_delivery": max(0, (today - day).days) if day else None, "invoice": (customer_invoicing.for_shipment(s.reference) if step == "add_inland_freight" else None), "has_pod": has_pod, "has_freight_invoice": has_inv, "next_step": step,
                          "next_step_text": {"chase_pod": "Ask the forwarder for the proof of delivery", "chase_freight_invoice": "Ask the forwarder for the freight invoice",
                                             "add_inland_freight": "Both are on file: add the destination inland freight to the sales order and prepare the invoice"}[step]})
    items.sort(key=lambda r: -(r["days_since_delivery"] or 0))
    return {"total": len(items), "items": items, "counts": {k: sum(1 for i in items if i["next_step"] == k) for k in ("chase_pod", "chase_freight_invoice", "add_inland_freight")},
            "note": "A document counts as on file when a file with a matching name (POD, proof of delivery, delivery receipt, invoice) is attached to the shipment. A person still checks it."}


def draft(shipment_id: int, kind: Any, to: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    if not isinstance(kind, str) or kind not in KINDS:
        raise FollowUpError(422, "Ask for pod or freight_invoice.")
    addr = str(to or "").strip()
    if not addr:                                                                                  # no address typed: use the one on file, or say exactly what is missing
        from app.services.quote_sheet import _toks

        with SessionLocal() as db:
            s0 = db.get(ShipmentDB, shipment_id)
            if s0 is None:
                raise FollowUpError(404, "No such shipment.")
            found = _forwarder_found(db)
            note = email_missing_note(s0.forwarder, found)
            if note:
                raise FollowUpError(422, note)
            addr = next(iter(found[_toks(s0.forwarder)]))
    if not _plain_address(addr):
        raise FollowUpError(422, "Give the forwarder's email address as a plain address (name@company.com).")
    with SessionLocal() as db:
        s = db.get(ShipmentDB, shipment_id)
        if s is None:
            raise FollowUpError(404, "No such shipment.")
        ident = ", ".join(x for x in (s.reference and f"reference {s.reference}", s.container_no and f"container {s.container_no}") if x) or f"shipment {s.id}"
        fwd = (s.forwarder or "").strip()
    what = KINDS[kind]
    body = "\n".join(["Hello,", "", f"Could you please send us the {what} for {ident}? It was delivered and we are closing the job.", "", "Thank you,", "Allied Welding Systems"])
    args = {"to": addr, "subject": f"{what.capitalize()} needed: {ident}", "body": body, "_audience": "forwarder"}
    try:
        action = agent._propose(TOOLS["send_email"], args, user)
    except ValueError as exc:                                                                      # the outbound guard refused (for example the reference names the customer): say why, in its own words
        raise FollowUpError(422, str(exc) or "That draft was refused.")
    audit_log(action="FOLLOW_UP_DRAFTED", resource_type="SHIPMENT", resource_id=str(shipment_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{kind} to {addr[:80]}")
    return {"drafted": True, "action_id": action["id"], "to": addr, "subject": args["subject"], "forwarder": fwd or None, "message": "Draft saved for approval. Nothing was sent."}


def handoff_draft(po_id: int, to: Any, note: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """After the engineers approve the vendor's photos (Gate 2): a draft to the forwarder with the PO number, WHICH VENDOR has it (name and address are fine here), that the goods are ready, and Allied's own packing list
    attached when there is one. The forwarder then collects the goods and books the freight. Blocked while Gate 2 is not passed (a manager's written override counts). Never names the customer. Nothing is sent."""
    from app.services import gates, import_paperwork
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS
    from app.services.coordination import blind, jobs, purchase_orders

    try:
        po = purchase_orders.get(po_id)
    except (LookupError, ValueError):
        raise FollowUpError(404, "No such purchase order.")
    if po.get("status") not in ("APPROVED", "SENDING", "SENT", "ACKNOWLEDGED"):
        raise FollowUpError(409, "This purchase order is not approved and sent to the vendor, so there is nothing for the forwarder to collect.")
    addr = str(to or "").strip()
    if not _plain_address(addr):
        raise FollowUpError(422, "Give the forwarder's email address as a plain address (name@company.com).")
    why = gates.blocked(po.get("job_id"), 2, po_id)
    if why:
        raise FollowUpError(409, why)
    text = " ".join(str(note or "").split())[:500]
    if re.search(r"(?i)\$|\d[\d,]*\.\d{2}(?!\d)|(?<![a-z])(?:usd|invoice|invoices|cost|costs|price|prices|pricing|deposit|payment|paid|wire|quote|markup|margin|tariff)(?![a-z])", text):
        raise FollowUpError(422, "The note mentions money or a price. A forwarder is told only where the goods are and when to collect them: take the amount out.")
    if text:
        names = list(blind.customer_names())
        try:
            names.append(str(jobs.get(po["job_id"]).get("customer") or ""))
        except Exception:  # noqa: BLE001
            pass
        if blind.found(text, [n for n in names if n], min_len=2):
            raise FollowUpError(422, "The note names the customer. A forwarder is never told the customer's name; take it out.")
    number = po.get("po_number") or str(po["id"])
    address = purchase_orders._vendor_address(po["vendor"]) or ""
    attach, attached = [], []
    try:
        if import_paperwork.build(po_id).get("lines"):
            name = f"Packing list PO {number}.pdf"
            attach, attached = [{"type": "packing_list", "id": po_id, "name": name}], [name]
    except Exception:  # noqa: BLE001 - no packing list can be made (no lines, cancelled): the draft says so
        pass
    lines = ["Hello,", "", f"The engineers have approved the photos of the goods on Allied PO {number}. They are ready to be collected.", "", f"Vendor holding the goods: {po['vendor']}" + (f"\nAddress: {address}" if address else ""), ""]
    lines.append("Our packing list for this order is attached." if attached else "We do not have a packing list for this order yet; we will send it as soon as we do.")
    if text:
        lines += ["", text]
    lines += ["", "Please collect the goods, book the freight and let us know the pickup date and the weekly transit updates.", "", "Thank you,", "Allied Welding Systems"]
    args = {"to": addr, "subject": f"Goods ready for pickup: Allied PO {number} ({po['vendor']})", "body": "\n".join(lines), "_audience": "forwarder", "_attach": attach, "_attachments": [{"name": n, "size": None} for n in attached], "_job_id": po.get("job_id")}
    action = agent._propose(TOOLS["send_email"], args, user)
    audit_log(action="FORWARDER_HANDOFF_DRAFTED", resource_type="PURCHASE_ORDER", resource_id=str(po_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"to {addr[:80]}")
    return {"drafted": True, "action_id": action["id"], "to": addr, "subject": args["subject"], "attached": attached, "message": "Draft saved for approval. Nothing was sent."}


def file_paper(shipment_id: int, kind: Any, filename: str, data: bytes, user: Dict[str, Any]) -> Dict[str, Any]:
    """A person files a delivery paper they have (a proof of delivery or the freight invoice) on the shipment: it is stored with a name that says what it is, so the chase row clears. Nothing is read from the file."""
    from app.services.coordination import files

    if not isinstance(kind, str) or kind not in KINDS:
        raise FollowUpError(422, "Say which it is: pod (proof of delivery) or freight_invoice.")
    with SessionLocal() as db:
        if db.get(ShipmentDB, shipment_id) is None:
            raise FollowUpError(404, "No such shipment.")
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", str(filename or "document.pdf")).strip(" ._")[-90:] or "document.pdf"
    label = "Proof of delivery" if kind == "pod" else "Freight invoice"
    try:
        saved = files.add("shipment", str(shipment_id), f"{label} - {base}", data, user)
    except (ValueError, LookupError) as exc:
        raise FollowUpError(422, str(exc))
    audit_log(action="DELIVERY_PAPER_FILED", resource_type="SHIPMENT", resource_id=str(shipment_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{kind}: {base[:60]}")
    return {"filed": True, "file_id": saved.get("id"), "name": saved.get("filename") or f"{label} - {base}", "next": next((i["next_step"] for i in listing()["items"] if i["shipment_id"] == shipment_id), "done")}


def mail_for(shipment_id: int, limit: int = 10) -> List[Dict[str, Any]]:
    """Recent incoming emails that mention this shipment's reference or container: where the delivery paper probably is. The attachments are not kept, so a person downloads the paper and files it."""
    from datetime import datetime, timedelta, timezone

    from app.models.db_models import MailLogDB

    with SessionLocal() as db:
        s = db.get(ShipmentDB, shipment_id)
        if s is None:
            raise FollowUpError(404, "No such shipment.")
        keys = [k for k in (s.reference, s.container_no, s.awb) if k and len(str(k).strip()) >= 4]
        if not keys:
            return []
        since = datetime.now(timezone.utc) - timedelta(days=90)
        out = []
        for m in db.query(MailLogDB).filter(MailLogDB.direction == "in", MailLogDB.created_at >= since).order_by(MailLogDB.id.desc()).limit(600).all():
            hay = f"{m.subject} {m.summary or ''}".casefold()
            if any(re.search(r"(?<![a-z0-9])" + re.escape(str(k).casefold()) + r"(?![a-z0-9])", hay) for k in keys):
                out.append({"id": m.id, "from": m.sender, "subject": m.subject, "received_at": m.received_at.isoformat() if m.received_at else None})
            if len(out) >= max(1, min(int(limit), 30)):
                break
        return out
