"""Money owed, in one place (managers and administrators only): what customers owe us (open invoices read from the Sage files already imported into the app) and what we owe vendors (vendor payments that
are due and unpaid, and open vendor bills), each with due this week, overdue and a link. Amounts are in each record's own currency (USD unless the record says otherwise): never added across currencies.
Reading only: nothing here changes a record, sends anything or reaches Sage."""
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal
from app.models.db_models import SageBillDB, SageInvoiceDB, SagePaymentDB


def _d(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _f(v: Any) -> float:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return 0.0


def _say(total: Dict[str, float]) -> str:
    return ", ".join(f"{c} {v:,.2f}" for c, v in sorted(total.items())) or "nothing"


def _bucket(items: List[Dict[str, Any]], today: date) -> Dict[str, Any]:
    week = today + timedelta(days=7)
    tot: Dict[str, Decimal] = {}
    over: Dict[str, Decimal] = {}
    soon: Dict[str, Decimal] = {}
    for i in items:
        cur, amt, due = i["currency"], Decimal(str(i["amount"])), _d(i.get("due_on"))
        tot[cur] = tot.get(cur, Decimal("0")) + amt
        i["overdue"] = bool(due and due < today)
        i["days_overdue"] = (today - due).days if i["overdue"] else 0
        i["due_this_week"] = bool(due and today <= due <= week)
        if i["overdue"]:
            over[cur] = over.get(cur, Decimal("0")) + amt
        if i["due_this_week"]:
            soon[cur] = soon.get(cur, Decimal("0")) + amt
    items.sort(key=lambda i: (not i["overdue"], not i["due_this_week"], i.get("due_on") or "9999"))
    to_f = lambda d: {c: float(round(v, 2)) for c, v in d.items()}
    return {"count": len(items), "total": to_f(tot), "overdue_total": to_f(over), "due_this_week_total": to_f(soon),
            "overdue_count": sum(1 for i in items if i["overdue"]), "due_this_week_count": sum(1 for i in items if i["due_this_week"]), "items": items}


def summary(today: Optional[date] = None, limit: int = 50) -> Dict[str, Any]:
    from app.services import lateness, payments
    from app.services.coordination import purchase_orders

    today = today or lateness.today()
    owe_us: List[Dict[str, Any]] = []
    we_owe: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        paid: Dict[str, Decimal] = {}
        for p in db.query(SagePaymentDB):
            paid[str(p.invoice_number)] = paid.get(str(p.invoice_number), Decimal("0")) + Decimal(p.amount or 0)
        for inv in db.query(SageInvoiceDB).order_by(SageInvoiceDB.due_date):
            open_amt = inv.amount_due if inv.amount_due is not None else Decimal(inv.total or 0) - paid.get(str(inv.invoice_number), Decimal("0"))
            if _f(open_amt) <= 0:
                continue
            from urllib.parse import quote

            owe_us.append({"who": inv.customer_name or inv.customer_id or "a customer", "what": f"Invoice {inv.invoice_number}", "amount": _f(open_amt), "currency": "USD", "due_on": inv.due_date,
                           "link": f"/orders?kind=so&ref={quote(str(inv.sales_order), safe='')}" if inv.sales_order else "/orders", "sales_order": inv.sales_order, "customer_po": inv.customer_po})
        for b in db.query(SageBillDB).order_by(SageBillDB.due_date):
            amt = b.amount_due if b.amount_due is not None else b.amount
            if _f(amt) <= 0:
                continue
            we_owe.append({"who": b.vendor_name or b.vendor_id or "a vendor", "what": f"Bill {b.bill_number}", "amount": _f(amt), "currency": "USD", "due_on": b.due_date,
                           "link": "/payments", "po_number": b.po_number})
    for t in payments.due_list():
        we_owe.append({"who": t.get("vendor") or "a vendor", "what": f"{t.get('label') or 'Payment'} on PO {t.get('po_number') or ''}".strip(), "amount": _f(t.get("amount")), "currency": t.get("currency") or "USD",
                       "due_on": t.get("due_on"), "link": purchase_orders.po_link(t["po_id"]), "po_number": t.get("po_number"), "job_ref": t.get("job_ref"), "tranche_id": t.get("id")})
    from app.models.db_models import PaymentScheduleDB, PurchaseOrderDB

    with SessionLocal() as db:                                           # a sent purchase order with no payment plan still owes its whole total: say so, per PO
        planned = {r[0] for r in db.query(PaymentScheduleDB.po_id).filter(PaymentScheduleDB.status != "CANCELLED")}
        for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status.in_(("SENT", "ACKNOWLEDGED"))).order_by(PurchaseOrderDB.id):
            if po.id in planned:
                continue
            total = payments.po_total(po)
            if total <= 0:
                continue
            we_owe.append({"who": po.vendor or "a vendor", "what": f"PO {po.po_number or po.id}: no payment plan set", "amount": _f(total), "currency": po.currency or "USD", "currency_stated": bool(po.currency),
                           "due_on": None, "link": purchase_orders.po_link(po.id, po.po_number, known=True), "po_number": po.po_number, "po_id": po.id, "no_payment_plan": True,
                           "note": "Sent, and no payment plan is set, so the full total counts as owed until one is set or it is paid."})
    a, b2 = _bucket(owe_us, today), _bucket(we_owe, today)
    b2["no_payment_plan_count"] = sum(1 for i in b2["items"] if i.get("no_payment_plan"))
    for x, who in ((a, "Customers owe us"), (b2, "We owe vendors")):
        x["state"] = "owed" if x["count"] else "none_recorded"
        x["say"] = (f"{who} {_say(x['total'])}." if x["count"]
                    else ("No open customer invoice is recorded as owed to us." if x is a else "No vendor bill, payment plan or sent purchase order is recorded as owed. That means none is recorded here, not that every vendor is paid."))
        x["items"] = x["items"][:max(1, min(int(limit), 200))]
    return {"as_of": today.isoformat(), "customers_owe_us": a, "we_owe_vendors": b2,
            "text": (f"Customers owe us {_say(a['total'])} ({a['overdue_count']} overdue, {a['due_this_week_count']} due this week). "
                     f"We owe vendors {_say(b2['total'])} ({b2['overdue_count']} overdue, {b2['due_this_week_count']} due this week)." if b2["count"] else b2["say"])}
