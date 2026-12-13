"""Add a vendor to the master vendor list from a chase that dead-ended ("not on the vendor list"). A manager only; a preview first, then a confirm that must carry the preview's version.
It uses the same audited master-list import as every other vendor edit (csv_import_service), so the list stays the one source of a vendor's address. Nothing is emailed."""
import hashlib
import re
from typing import Any, Dict, Optional

from app.core.audit import audit_log

class VendorAddError(ValueError):
    pass


def _version(name: str, email: str) -> str:
    return hashlib.sha1(f"{name.strip().casefold()}|{email.strip().lower()}".encode()).hexdigest()[:12]


def _new_id(name: str, taken: set) -> str:
    base = re.sub(r"[^A-Z0-9]", "", name.upper())[:12] or "VENDOR"
    vid, n = base, 2
    while vid in taken:
        vid = f"{base[:10]}{n}"
        n += 1
    return vid


def _clean(name: Any, email: Any) -> tuple:
    from app.services import contact_book, master_vendors

    n = contact_book.clean_name(name, "the vendor's name", VendorAddError)
    e = str(email or "").strip()
    if not contact_book.valid_address(e):
        raise VendorAddError("Give one plain email address for the vendor (no second address, no name in front).")
    if master_vendors.is_internal({"vendor_name": n, "email": e}):
        raise VendorAddError("That is Allied's own name or address, not a vendor.")
    return n, e


def _not_a_customer(n: str, e: str) -> None:
    from app.services import contact_book

    if contact_book.is_customer_name(n):
        raise VendorAddError(f"{n} is a customer, not a vendor. A vendor is never added under a customer's name.")
    if contact_book.mailbox(e) in contact_book.customer_addresses():
        raise VendorAddError("That address belongs to a customer (or a customer's contact), so it cannot be a vendor's address.")


def who_can_add() -> str:
    """The managers' names, for the "ask a manager" line shown to someone who cannot add a vendor (never an email address)."""
    from app.services.staff_names import who_to_ask

    return who_to_ask()


def add(name: Any, email: Any, user: Dict[str, Any], confirm: bool = False, version: Optional[str] = None, vendor_job_id: Any = None, kind: Optional[str] = None) -> Dict[str, Any]:
    from app.services import master_vendors, records

    if str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN"):
        raise PermissionError(f"Only a manager can add a vendor to the vendor list. Ask {who_can_add()}.")
    n, e = _clean(name, email)
    _not_a_customer(n, e)
    existing = master_vendors.get(n)
    if existing and master_vendors.is_internal(existing):
        raise VendorAddError("That is Allied's own stock and shop services, not a vendor.")
    if existing and master_vendors.email_for(n):
        raise VendorAddError(f"{existing.get('vendor_name') or n} is already on the vendor list with an address.")
    ver = _version(n, e)
    similar = [s for s in master_vendors.suggest(n, 5)]
    redraft = ({"label": "Draft the chase again", "method": "POST", "path": "/api/v1/ai/vendor-reply-draft", "body": {"vendor_job_id": vendor_job_id, "kind": kind}} if vendor_job_id else None)
    if not confirm:
        return {"added": False, "name": n, "email": e, "version": ver, "similar": similar, "blank_address_row": (existing or {}).get("vendor_id"),
                "message": ("A similar vendor is already listed: pick it instead, or confirm to add this one as a new vendor." if similar else "This will add the vendor to the vendor list with this address. Nothing is sent."),
                "confirm": {"label": f"Add {n} to the vendor list", "method": "POST", "path": "/api/v1/vendor-list/add", "body": {"name": n, "email": e, "confirm": True, "version": ver,
                                                                                                                               "vendor_job_id": vendor_job_id, "kind": kind}}}
    if version != ver:
        raise VendorAddError("The name or address changed since you looked. Look again, then confirm.")
    if existing:                                                                  # listed but with no address: fill the address (the same audited write as PATCH /records/vendor/{id})
        vid = existing["vendor_id"]
        records.set_vendor_email(vid, e, user)
    else:
        import csv
        import io

        from app.services.csv_import_service import csv_import_service

        vid = _new_id(n, set(master_vendors.rows().keys()))
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["vendor_id", "vendor_name", "email"], lineterminator="\n")
        w.writeheader()
        w.writerow({"vendor_id": vid, "vendor_name": n, "email": e})
        res = csv_import_service.import_csv(buf.getvalue(), "VENDORS", actor_email=user.get("email", "system"), actor_role=user.get("role", "SYSTEM"))
        if res.records_created + res.records_updated < 1:
            raise VendorAddError("; ".join(res.errors)[:300] or "The vendor was not added.")
    audit_log("VENDOR_ADDED_TO_LIST", "master_vendors", vid, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{n} ({e}) added from a chase")
    return {"added": True, "vendor_id": vid, "name": n, "email": e, "message": f"{n} is on the vendor list now.", "redraft": redraft}
