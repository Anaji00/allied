"""How long since we last touched a customer, and the Chase draft for a quiet one. Read-only except the draft, which waits for approval; nothing is sent."""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal
from app.models.db_models import RfqDB

QUIET_DAYS = 14


def _aware(d: Any) -> Optional[datetime]:
    if not isinstance(d, datetime):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def last_touch_by_customer() -> Dict[str, Dict[str, Any]]:
    """customer name (casefold) -> {name, at, email, rfq}: the latest RFQ activity (received, quoted, chased) or note for that company. One pass, no per-row queries."""
    out: Dict[str, Dict[str, Any]] = {}
    with SessionLocal() as db:
        for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None)):
            name = (r.customer or "").strip()
            if not name:
                continue
            at = max((x for x in (_aware(r.received_at), _aware(r.quoted_at), _aware(r.last_follow_up_at), _aware(r.acknowledged_at)) if x), default=None)
            cur = out.setdefault(name.casefold(), {"name": name, "at": None, "email": None, "rfq": None})
            if r.contact_email and not cur["email"]:
                cur["email"] = r.contact_email
            if at and (cur["at"] is None or at > cur["at"]):
                cur["at"], cur["rfq"] = at, r.number
    return out


def days_since(at: Any, now: Optional[datetime] = None) -> Optional[int]:
    a = _aware(at)
    return None if a is None else max(0, ((now or datetime.now(timezone.utc)) - a).days)


def annotate(rows: List[Dict[str, Any]], name_key: str = "customer") -> None:
    """Adds days_since_last_touch (None when unknown) and last_touch_on to each row that names a customer."""
    touch = last_touch_by_customer()
    now = datetime.now(timezone.utc)
    for row in rows:
        t = touch.get(str(row.get(name_key) or "").strip().casefold())
        row["days_since_last_touch"] = days_since(t["at"], now) if t else None
        row["last_touch_on"] = t["at"].date().isoformat() if t and t["at"] else None


def quiet(min_days: int = QUIET_DAYS, limit: int = 20) -> List[Dict[str, Any]]:
    """Customers with a live quote or recent work whose last touch is at least min_days ago, longest quiet first."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        live = {(r.customer or "").strip().casefold() for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None), RfqDB.status == "QUOTE_SENT", RfqDB.closed_at.is_(None))}
    rows = []
    for key, t in last_touch_by_customer().items():
        d = days_since(t["at"], now)
        if key in live and d is not None and d >= min_days:
            rows.append({"customer": t["name"], "days_since_last_touch": d, "last_touch_on": t["at"].date().isoformat(), "rfq": t["rfq"], "has_address": bool(t["email"]),
                         "chase": {"label": "Draft a chase", "method": "POST", "path": f"/api/v1/quiet-customers/chase", "body": {"customer": t["name"]}}})
    rows.sort(key=lambda r: -r["days_since_last_touch"])
    return rows[:limit]


def chase_draft(customer: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """A friendly check-in addressed to the customer's quote contact: a DRAFT, customer-blind (no vendor, no sales order number, no costs)."""
    from app.services import actions, contacts, leads

    want = str(customer or "").strip().casefold()
    live_row = None
    with SessionLocal() as db:
        for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None), RfqDB.status == "QUOTE_SENT", RfqDB.closed_at.is_(None)).order_by(RfqDB.id.desc()):
            if (r.customer or "").strip().casefold() == want:
                live_row = (r.number, (r.customer or "").strip(), (r.contact_email or "").strip(),
                            max((x for x in (_aware(r.quoted_at), _aware(r.last_follow_up_at), _aware(r.received_at), _aware(r.acknowledged_at)) if x), default=None))
                break
    if not live_row:
        raise LookupError("No open sent quote on file for that company.")
    ref, name, email, at = live_row
    d = days_since(at)
    if not email:
        return {"drafted": False, "needs_address": True, "customer": name, "action": {"label": f"Add a quote contact for {name}", "method": "POST", "path": "/api/v1/customers/quote-contact", "body": {"company": name, "name": "", "email": "", "phone": ""}, "needs_input": ["name", "email"], "role": "OPERATOR"}, "message": f"No address on file for {name}. Add one, then ask again. Nothing was drafted."}
    if contacts.purpose_of(email) in ("invoices", "shipping"):
        raise ValueError("That address looks like an accounts or shipping address. Add a quote contact first, then chase.")
    if leads.blocked(email):
        raise ValueError("That address is on the do-not-contact list. Nothing was drafted.")
    body = (f"Hello {name},\n\nI am checking in on the quote we sent ({ref}). "
            "Do you have any questions, or would you like us to change anything? Happy to adjust quantities or lead time.\n\nBest regards,\nAllied Welding Systems")
    out = actions.email_draft("rfq", ref, user, to=email, subject=f"Following up on your quote {ref}", body=body, audience="customer", include_summary=False)
    return {**out, "kind": "chase", "customer": name, "days_since_last_touch": d}
