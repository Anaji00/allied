"""Work that is done but not billed, and cash in against cash out for each job. Read only; money is for managers, everyone on staff sees the queue itself.

A job is "unbilled" when it has a sales order, it is not closed or retired, something has been delivered (a finished shipment, or the order says shipped), and Sage has no invoice for that order
(by sales order number or the customer's PO number). Sage's invoices and receipts come from the imported file, so the queue is only as fresh as the last import: it says when that was."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.core.clock import business_date_of, business_today
from app.core.database import SessionLocal
from app.core.usd import only_usd  # noqa: F401  (everything here is US dollars)
from app.models.db_models import (JobDB, OrderDB, PaymentScheduleDB, PaymentTrancheDB, PurchaseOrderDB, SageImportDB, SageInvoiceDB, SagePaymentDB, ShipmentDB, VendorPaymentDB)

ZERO = Decimal("0")
DELIVERED_ORDER = {"SHIPPED", "DELIVERED", "COMPLETE", "COMPLETED"}
FINISHED_SHIPMENT = {"GATE_OUT", "DELIVERED", "EMPTY_RETURNED"}


def _manager(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


def _d(v: Any) -> Decimal:
    try:
        return Decimal(str(v)) if v is not None else ZERO
    except Exception:  # noqa: BLE001
        return ZERO


def _m(v: Decimal) -> str:
    return f"{v.quantize(Decimal('0.01')):.2f}"


def _aware(at: Any) -> Optional[datetime]:
    return None if at is None else (at if at.tzinfo else at.replace(tzinfo=timezone.utc))


def _last_import(db) -> Optional[str]:
    row = db.query(SageImportDB).order_by(SageImportDB.id.desc()).first()
    at = _aware(row.imported_at) if row is not None else None
    return at.isoformat() if at else None


def _delivered(db, job: JobDB, order: Optional[OrderDB]) -> Optional[str]:
    """Why we think it was delivered (a short phrase), or None."""
    if order is not None and str(order.status or "").upper() in DELIVERED_ORDER:
        return f"the order is marked {str(order.status).lower()}"
    for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job.id, PurchaseOrderDB.po_number.isnot(None)):
        for s in db.query(ShipmentDB).filter(ShipmentDB.reference == f"PO {po.po_number}"):
            if str(s.status or "").upper() in FINISHED_SHIPMENT:
                return f"shipment {s.reference} is {str(s.status).lower().replace('_', ' ')}"
    return None


def _invoices(db, job: JobDB, order: Optional[OrderDB]) -> List[SageInvoiceDB]:
    so = str(job.sales_order_number or "").strip()
    po = str(getattr(order, "customer_po_number", "") or "").strip()
    out: List[SageInvoiceDB] = []
    if so:
        out += db.query(SageInvoiceDB).filter(SageInvoiceDB.sales_order == so).all()
    if po:
        cid = str(getattr(order, "customer_id", "") or "").strip()      # a PO number alone is not enough: PO numbers repeat across customers
        out += [i for i in db.query(SageInvoiceDB).filter(SageInvoiceDB.customer_po == po).all() if i not in out and cid and str(i.customer_id or "").strip() == cid]
    return out


def unbilled(user: Dict[str, Any], min_days: int = 0) -> Dict[str, Any]:
    """The queue: delivered, not invoiced, oldest first."""
    money = _manager(user)
    today = business_today()
    items: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        for job in db.query(JobDB).filter(JobDB.retired_at.is_(None), JobDB.closed_at.is_(None), JobDB.sales_order_number.isnot(None)).order_by(JobDB.id).limit(2000):
            order = db.query(OrderDB).filter(OrderDB.sales_order_number == job.sales_order_number).first()
            why = _delivered(db, job, order)
            if not why or _invoices(db, job, order):
                continue
            since = _aware(order.created_at if order is not None and getattr(order, "created_at", None) else job.created_at)
            age = max(0, (today - business_date_of(since)).days) if since else 0
            if age < max(0, int(min_days)):
                continue
            customer_name = job.customer or (order.customer_name if order else None)
            from app.services import customer_invoicing

            inv_pref = customer_invoicing.for_customer(customer_name)
            items.append({"job_id": job.id, "job_ref": job.ref, "title": job.title, "customer": customer_name, "sales_order_number": job.sales_order_number,
                          "customer_po_number": order.customer_po_number if order else None, "why": why, "waiting_days": age,
                          "invoice_method": inv_pref.get("invoice_method") or None,
                          "invoice_instructions": inv_pref.get("invoice_instructions") or None,
                          "amount_to_bill": _m(_d(order.total_revenue)) if (money and order is not None and order.total_revenue is not None) else None})
        stamp = _last_import(db)
    items.sort(key=lambda r: -r["waiting_days"])
    return {"total": len(items), "items": items, "sage_file_imported_at": stamp,
            "note": "Delivered work with no invoice in the Sage file. The list is as fresh as the last Sage import" + ("" if stamp else " (no Sage file has been imported yet, so every delivered job shows here)") + "."}


def cash_by_job(user: Dict[str, Any], job_ref: str = "", limit: int = 200) -> Dict[str, Any]:
    """Cash in (customer payments in the Sage file) against cash out (vendor payments recorded here) for each job. Managers only."""
    if not _manager(user):
        raise PermissionError("Only a manager sees what came in and what went out.")
    rows: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        q = db.query(JobDB).filter(JobDB.retired_at.is_(None))
        if job_ref.strip():
            q = q.filter(JobDB.ref == job_ref.strip())
        for job in q.order_by(JobDB.id.desc()).limit(max(1, min(int(limit), 500))):
            order = db.query(OrderDB).filter(OrderDB.sales_order_number == job.sales_order_number).first() if job.sales_order_number else None
            invs = _invoices(db, job, order)
            numbers = [i.invoice_number for i in invs]
            billed = sum((_d(i.total) for i in invs), ZERO)
            received = sum((_d(p.amount) for p in db.query(SagePaymentDB).filter(SagePaymentDB.invoice_number.in_(numbers))), ZERO) if numbers else ZERO
            po_ids = [p.id for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job.id, PurchaseOrderDB.status != "CANCELLED")]
            committed = ZERO
            for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.id.in_(po_ids)) if po_ids else []:
                committed += sum((_d(ln.get("amount") if ln.get("amount") not in (None, "") else _d(ln.get("quantity", ln.get("qty", 0))) * _d(ln.get("unit_cost"))) for ln in (po.lines or []) if isinstance(ln, dict)), ZERO)
            paid = ZERO
            if po_ids:
                sched = [s.id for s in db.query(PaymentScheduleDB).filter(PaymentScheduleDB.po_id.in_(po_ids), PaymentScheduleDB.status != "CANCELLED")]
                tr = [t.id for t in db.query(PaymentTrancheDB).filter(PaymentTrancheDB.schedule_id.in_(sched))] if sched else []
                if tr:
                    paid = sum((_d(v.amount) for v in db.query(VendorPaymentDB).filter(VendorPaymentDB.tranche_id.in_(tr), VendorPaymentDB.voided_at.is_(None))), ZERO)
            if not (billed or received or paid or committed):
                continue
            rows.append({"job_id": job.id, "job_ref": job.ref, "customer": job.customer, "invoiced": _m(billed), "cash_in": _m(received), "still_owed_by_customer": _m(max(billed - received, ZERO)),
                         "vendor_committed": _m(committed), "cash_out": _m(paid), "still_to_pay_vendors": _m(max(committed - paid, ZERO)), "net_cash": _m(received - paid)})
        stamp = _last_import(db)
    return {"total": len(rows), "items": rows, "sage_file_imported_at": stamp, "currency": "USD",
            "note": "Cash in comes from the Sage file; cash out is the vendor payments recorded in this app. Both are as fresh as their source."}
