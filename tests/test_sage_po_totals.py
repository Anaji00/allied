"""The Sage purchase-order summary counts purchase orders (not lines), carries only what the file carries, and says when the file amount is not the approved PO's. Temp DB only."""
import uuid
from decimal import Decimal

from app.core.database import SessionLocal
from app.models.db_models import OrderDB, PurchaseOrderDB


def test_two_lines_of_one_po_are_one_po_and_a_difference_from_the_approved_po_is_said():
    from app.services.sage_export_service import sage_export_service

    po = f"7{uuid.uuid4().int % 10**6}"
    so = f"8{uuid.uuid4().int % 10**6}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"S{uuid.uuid4().hex[:8]}", customer_po_number="C-1", sales_order_number=so, customer_id="C", customer_name="Cust", status="NEW", currency="USD",
                       line_items=[{"item_id": "A", "description": "a", "quantity": 1, "unit_price": "900", "unit_cost": "740.00", "preferred_vendor": "NIBROCK"},
                                   {"item_id": "B", "description": "b", "quantity": 1, "unit_price": "900", "unit_cost": "540.00", "preferred_vendor": "NIBROCK"},
                                   {"item_id": "C", "description": "no PO yet", "quantity": 1, "unit_price": "10", "unit_cost": "99.00", "preferred_vendor": "OTHERV"}],
                       purchase_orders={"NIBROCK": po}))
        db.add(PurchaseOrderDB(job_id=987654, po_number=po, vendor="NIBROCK", status="APPROVED", lines=[{"qty": 1, "item": "A", "unit_cost": 740, "amount": 740}]))
        db.commit()
    s = sage_export_service.get_batch_summary(only_new=True)
    row = next(r for r in s.purchase_order_detail if r["po_number"] == po)
    assert row["lines"] == 2 and row["file_amount"] == Decimal("1280.00") and row["approved_amount"] == Decimal("740.00") and row["differs"] is True
    assert any(po in d and "740.00" in d and "1,280.00" in d for d in s.purchase_order_differences)
    assert not any(r["vendor"] == "OTHERV" for r in s.purchase_order_detail)                       # a line with no issued PO number is not in the file, so not in the totals
    assert s.purchase_orders_count == len(s.purchase_order_detail)
