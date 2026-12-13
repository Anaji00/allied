"""Vendors that do not start work until the deposit is paid (master vendor list column `starts_after_deposit`).
For such a vendor's order the lead time only starts once the deposit tranche (the first payment of the PO's schedule) is PAID, so the order is "waiting for the deposit" and not "on track".
Reading only, and money-free: it says whether the deposit is paid, never an amount."""
from typing import Any, Dict, Optional

from app.core.database import SessionLocal
from app.models.db_models import PaymentScheduleDB, PaymentTrancheDB, PurchaseOrderDB

SENTENCE = "Waiting for the deposit: this vendor does not start until it is paid, so its lead time has not begun."


def deposit_paid(po_id: Optional[int]) -> Optional[bool]:
    """True/False for the first tranche of the PO's active schedule; None when the PO has no schedule yet."""
    if not po_id:
        return None
    with SessionLocal() as db:
        s = db.query(PaymentScheduleDB).filter(PaymentScheduleDB.po_id == po_id, PaymentScheduleDB.status == "ACTIVE").order_by(PaymentScheduleDB.id.desc()).first()
        if s is None:
            return None
        t = db.query(PaymentTrancheDB).filter(PaymentTrancheDB.schedule_id == s.id, PaymentTrancheDB.status != "VOID").order_by(PaymentTrancheDB.seq).first()
        return None if t is None else t.status == "PAID"


def status(vendor: Any, po_id: Optional[int] = None, po_number: Optional[str] = None) -> Dict[str, Any]:
    """{applies, waiting, deposit_paid, sentence}. `applies`: the master list says this vendor starts after the deposit. `waiting`: it applies and the deposit is not paid (no schedule yet counts as not paid)."""
    from app.services import master_vendors

    if not master_vendors.starts_after_deposit(vendor):
        return {"applies": False, "waiting": False, "deposit_paid": None, "sentence": ""}
    if not po_id and po_number:
        with SessionLocal() as db:
            po = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number == str(po_number)).first()
            po_id = po.id if po else None
    paid = deposit_paid(po_id)
    waiting = paid is not True
    return {"applies": True, "waiting": waiting, "deposit_paid": paid, "sentence": SENTENCE if waiting else "The deposit is paid, so this vendor has started."}
