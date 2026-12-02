"""Make a customer from a lead: the lead's company becomes a customer account (or is linked to one that already exists), its contact becomes a person on that account. NOTHING is sent and NOTHING is written
to Sage or monday: the customer is added to the app's own master customer list (the same list the catalogue importer keeps), the lead is NEVER deleted or archived, the do-not-contact list is never touched,
and the lead's status changes only when `mark_won` is true.

A second call for the same lead returns the same account (`created` false): the link is remembered as a tag on the lead. A company that already looks like an existing account (same name, a listed alias,
or the same mail domain) is not duplicated: the call answers 409 with the candidates unless an account is chosen (`account_id`) or a manager forces a new one with a reason (`force_new`)."""
import re
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import LeadAccountDB, LeadContactDB, LeadDB, RecordTagDB, VendorContactDB

_SAGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")
_TAG = "customer:"


class MakeCustomerError(Exception):
    def __init__(self, status: int, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra or {}


def _flag(body: Dict[str, Any], key: str) -> bool:
    """A yes/no field: a real true/false (or the exact words true/false). Anything else is refused, because "false" or "0" read as true would mark a lead Won when the caller said no."""
    v = body.get(key)
    if v is None or isinstance(v, bool):
        return bool(v)
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    raise MakeCustomerError(422, f"{key} must be true or false.")


def _manager(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


def _domain(email: Any) -> str:
    e = str(email or "").strip().lower()
    return e.rsplit("@", 1)[1] if "@" in e else ""


def _linked_ref(db, lead_id: int) -> Optional[str]:
    tag = db.query(RecordTagDB).filter(RecordTagDB.item_kind == "lead", RecordTagDB.item_ref == str(lead_id), RecordTagDB.tag.like(_TAG + "%")).first()
    return tag.tag[len(_TAG):] if tag is not None else None


def _candidates(company: str, domains: List[str]) -> List[Dict[str, Any]]:
    """Existing customer accounts this company may already be: same name, a listed spelling (alias or family), or the same mail domain (never a public provider or Allied's own)."""
    from app.services import accounts, contacts, organize

    key = accounts._canon_key(company)
    wanted = {d for d in domains if d and d not in accounts._own_domains() and not accounts._is_public(d)}
    found: Dict[str, Dict[str, Any]] = {}
    people_dom: Dict[str, set] = {}
    with SessionLocal() as db:
        for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(5000):
            if c.company:
                people_dom.setdefault(accounts._canon_key(c.company), set()).add(_domain(c.email))
    for r in contacts.listing("customer", limit=1000)["items"]:
        how = None
        rkey = accounts._canon_key(r["name"])
        if key and rkey == key:
            how = "name"
        elif wanted and (_domain(r.get("email")) in wanted or wanted & people_dom.get(rkey, set())):
            how = "mail domain"
        if how:
            found[r["ref"]] = {"id": accounts.account_id("customer", r["ref"]), "name": r["name"], "kind": "customer", "matched_by": how}
    try:
        listed = organize.resolve(company).get("company")
    except Exception:  # noqa: BLE001
        listed = None
    if listed:
        lk = accounts._canon_key(listed)
        for r in contacts.listing("customer", limit=1000)["items"]:
            if accounts._canon_key(r["name"]) == lk and r["ref"] not in found:
                found[r["ref"]] = {"id": accounts.account_id("customer", r["ref"]), "name": r["name"], "kind": "customer", "matched_by": "listed spelling"}
    return list(found.values())[:10]


def _account_view(ref: str) -> Dict[str, Any]:
    from app.services import accounts

    row = accounts._find("customer", ref)
    return {"id": accounts.account_id("customer", row["ref"]), "name": row["name"], "kind": "customer"}


_LOCK = threading.Lock()


def make_customer(lead_id: int, body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """One call at a time (the app runs as one process), so a double click or five quick taps make one account: the later calls find the link the first one made and answer `created: false`."""
    with _LOCK:
        return _make_customer(lead_id, body, user)


def _make_customer(lead_id: int, body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import accounts

    body = body if isinstance(body, dict) else {}
    account_id = body.get("account_id")
    force_new = _flag(body, "force_new")
    reason = " ".join(str(body.get("reason") or "").split())[:300]
    mark_won = _flag(body, "mark_won")
    sage_id = str(body.get("sage_customer_id") or "").strip()
    owner = str(body.get("owner") or "").strip().lower()
    if sage_id and not _SAGE_ID.fullmatch(sage_id):
        raise MakeCustomerError(422, "The Sage customer ID must be 1 to 20 letters, numbers, dots, dashes or underscores, starting with a letter or number.")
    if owner and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", owner):
        raise MakeCustomerError(422, "The owner must be an email address.")
    if account_id not in (None, "") and not isinstance(account_id, str):
        raise MakeCustomerError(422, "The account id is text such as customer:C-100.")
    if force_new and not (_manager(user) and reason):
        raise MakeCustomerError(403, "Making a new account when one may already exist needs a manager and a written reason.")
    with SessionLocal() as db:
        lead = db.get(LeadDB, int(lead_id))
        if lead is None or lead.archived_at is not None:
            raise MakeCustomerError(404, "There is no such lead.")
        acct = db.get(LeadAccountDB, lead.account_id) if lead.account_id else None
        contact = db.get(LeadContactDB, lead.contact_id) if lead.contact_id else None
        company = (acct.company if acct else "") or ""
        domains = [d for d in {_domain(contact.email) if contact else "", str(acct.domain or "").strip().lower() if acct else ""} if d]
        lead_snapshot = {"id": lead.id, "status": lead.status}
        contact_snapshot = {"name": contact.name, "email": contact.email, "phone": contact.phone, "source": contact.source or lead.source, "consent": contact.consent_note} if contact else None
        done_ref = _linked_ref(db, lead.id)
    if not company.strip():
        raise MakeCustomerError(422, "This lead has no company name, so a customer cannot be made from it.")
    created, linked_existing, candidates = False, False, []
    if done_ref is not None:                                                                        # a second call: the same account, nothing new
        try:
            view = _account_view(done_ref)
        except accounts.AccountError:
            raise MakeCustomerError(409, "This lead was already made into a customer, but that customer is no longer on the list. Ask a manager.")
        ref = done_ref
        linked_existing = True
    elif account_id:
        kind, _, ref0 = str(account_id).partition(":")
        if kind != "customer" or not ref0:
            raise MakeCustomerError(422, "Choose a customer account (customer:<id>).")
        try:
            row = accounts._find("customer", ref0)
        except accounts.AccountError:
            raise MakeCustomerError(404, "There is no such customer account.")
        ref, view, linked_existing = row["ref"], _account_view(row["ref"]), True
    else:
        candidates = _candidates(company, domains)
        if candidates and not force_new:
            raise MakeCustomerError(409, "This company looks like an account that already exists. Choose it (account_id) or, as a manager with a reason, make a new one (force_new).", {"duplicate_candidates": candidates})
        ref = _create_master_customer(lead_snapshot["id"], company, contact_snapshot, sage_id, user)
        view, created = _account_view(ref), True
    with SessionLocal() as db:
        if contact_snapshot and (created or linked_existing) and done_ref is None:
            email = (contact_snapshot["email"] or "").strip().lower()
            known = db.query(VendorContactDB).filter(VendorContactDB.company == view["name"], VendorContactDB.email == (email or None)).first() if email else None
            if known is None:
                db.add(VendorContactDB(name=(contact_snapshot["name"] or email or "Contact")[:256], company=view["name"][:256], email=email or None, phone=contact_snapshot["phone"],
                                       notes=f"From lead #{lead_snapshot['id']}; source: {contact_snapshot['source'] or 'manual'}; consent: {contact_snapshot['consent'] or 'none recorded'}"[:500], created_by=user.get("email")))
        if done_ref is None and not db.query(RecordTagDB).filter(RecordTagDB.item_kind == "lead", RecordTagDB.item_ref == str(lead_snapshot["id"]), RecordTagDB.tag.like(_TAG + "%")).first():
            db.add(RecordTagDB(item_kind="lead", item_ref=str(lead_snapshot["id"]), tag=(_TAG + str(ref))[:40], added_by=user.get("email")))
            try:
                db.flush()
            except IntegrityError:                                                                    # a second call at the same moment made the link first: answer from that one
                db.rollback()
                first = _linked_ref(db, lead_snapshot["id"])
                if first is None:
                    raise MakeCustomerError(409, "This lead is being made into a customer by another request. Try again in a moment.")
                return {"account": _account_view(first), "lead": {"id": lead_snapshot["id"], "status": db.get(LeadDB, lead_snapshot["id"]).status}, "created": False, "linked_existing": True, "duplicate_candidates": []}
        lead = db.get(LeadDB, lead_snapshot["id"])
        if mark_won and lead.status != "Won":
            lead.status = "Won"
            lead.updated_at = datetime.now(timezone.utc)
        status = lead.status
        db.commit()
    if owner:
        from app.services import organize

        organize.set_owner("customer", str(ref), {"owner": owner}, user)
    audit_log(action="LEAD_MADE_CUSTOMER", resource_type="LEAD", resource_id=str(lead_snapshot["id"]), actor_email=user.get("email", ""), actor_role=user.get("role", ""),
              detail=f"{'created' if created else 'linked'} {view['id']}{'; forced: ' + reason if force_new else ''}{'; marked won' if mark_won else ''}"[:300])
    return {"account": view, "lead": {"id": lead_snapshot["id"], "status": status}, "created": created and done_ref is None, "linked_existing": linked_existing, "duplicate_candidates": candidates}


def _create_master_customer(lead_id: int, company: str, contact: Optional[Dict[str, Any]], sage_id: str, user: Dict[str, Any]) -> str:
    """Add the customer to the master customer list (the importer's own writer: a new account gets the shop's default terms and sales rep) and return its id."""
    import csv
    import io

    from app.core.container import get_entity_matcher
    from app.services.csv_import_service import csv_import_service

    matcher = get_entity_matcher()
    if sage_id and sage_id in matcher.customers_cache:
        raise MakeCustomerError(409, "That Sage customer ID is already used by another customer.")
    ref = sage_id or f"LEAD-{lead_id}"
    if ref in matcher.customers_cache:
        raise MakeCustomerError(409, "There is already a customer with this id. Choose it (account_id).")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator=chr(10))
    w.writerow(["customer_id", "customer_name", "email", "contact_name"])
    w.writerow([ref, company, (contact or {}).get("email") or "", (contact or {}).get("name") or ""])
    result = csv_import_service.import_csv(buf.getvalue(), "CUSTOMERS", user.get("email", "system"), user.get("role", "SYSTEM"))
    if getattr(result, "records_created", 0) != 1:
        raise MakeCustomerError(422, "The customer could not be added to the customer list: " + "; ".join(getattr(result, "errors", None) or [getattr(result, "message", "")])[:200])
    return ref
