"""How a customer wants its invoice: optional columns `invoice_method` (email, portal, SAP, other) and `invoice_instructions` (short text) in the master customer list, read through the same loader as the rest
of the list (it reloads when the file changes; a file without the columns keeps working, and every customer then simply has no method on file). Reading only: nothing here writes the list or sends anything.
A manager sets them with PATCH /records/customer/{ref}; the owner fills the data."""
import re
from typing import Any, Dict, Optional

_METHODS = {"email": "email", "e-mail": "email", "ap": "email", "accounts payable": "email", "portal": "portal", "coupa": "Coupa", "sap": "SAP", "other": "other"}


def method_of(value: Any) -> str:
    """The method as one of email, portal, SAP, other; "" when blank. Any other word is kept as typed ("Coupa" -> "other" is NOT guessed: it reads as typed)."""
    v = " ".join(str(value or "").split())
    return _METHODS.get(v.casefold(), v[:40])


def of_row(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{invoice_method, invoice_instructions, invoice_sentence} for a master customer row (all blank when the row has none)."""
    row = row or {}
    m, ins = method_of(row.get("invoice_method")), " ".join(str(row.get("invoice_instructions") or "").split())[:300]
    if ins:
        sentence = ins
    elif m:
        sentence = {"email": "This customer wants the invoice by email (Accounts Payable).", "portal": "This customer wants the invoice uploaded to their portal.", "Coupa": "This customer wants the invoice submitted through Coupa.", "SAP": "This customer wants the invoice sent through SAP.",
                    "other": "This customer has its own way of taking invoices: ask the owner."}.get(m, f"This customer wants the invoice by: {m}.")
    else:
        sentence = ""
    return {"invoice_method": m, "invoice_instructions": ins, "invoice_sentence": sentence}


def for_customer(name_or_id: Any) -> Dict[str, Any]:
    """Looks a customer up by master id or whole name (case and punctuation ignored); blank facts when it is not on the master list."""
    from app.core.container import get_entity_matcher

    key = str(name_or_id or "").strip()
    if not key:
        return of_row(None)
    cache = get_entity_matcher().customers_cache
    row = cache.get(key) or next((r for k, r in cache.items() if k.casefold() == key.casefold()), None)
    if row is None:
        want = re.sub(r"[^a-z0-9]+", "", key.casefold())
        row = next((r for r in cache.values() if want and re.sub(r"[^a-z0-9]+", "", str(r.get("customer_name") or "").casefold()) == want), None)
    return of_row(row)


def for_shipment(reference: Any) -> Dict[str, Any]:
    """The customer's invoicing facts for a shipment whose reference is "PO <number>" (the purchase order's job names the customer). {customer, invoice_*}; customer is None when it cannot be told."""
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, PurchaseOrderDB

    m = re.match(r"(?i)\s*PO\s+(\S+)", str(reference or ""))
    if not m:
        return {"customer": None, **of_row(None)}
    with SessionLocal() as db:
        po = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number == m.group(1)).first()
        job = db.get(JobDB, po.job_id) if po else None
        customer = job.customer if job else None
    return {"customer": customer, **for_customer(customer)}
