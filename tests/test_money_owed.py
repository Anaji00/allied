"""One place for money owed: managers and administrators only; per currency; overdue and due-this-week counted. Temp DB."""
from datetime import timedelta

from app.core.database import SessionLocal
from app.models.db_models import SageBillDB, SageInvoiceDB
from app.services import lateness
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS
from tests.test_po_sent_by_hand import _setup


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"mo-{role.lower()}@alliedweldingsystems.com", role)}


def test_owed_summary_counts_overdue_and_due_this_week_and_hides_from_operators(client, auth_enforced):
    from app.services.coordination import purchase_orders

    t = lateness.today()
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number="MO-INV-1", customer_name="Owes Us Co", invoice_date=(t - timedelta(days=40)).isoformat(), due_date=(t - timedelta(days=10)).isoformat(), total=1000, amount_due=400))
        db.add(SageInvoiceDB(invoice_number="MO-INV-2", customer_name="Owes Soon Co", invoice_date=t.isoformat(), due_date=(t + timedelta(days=3)).isoformat(), total=250, amount_due=250))
        db.add(SageInvoiceDB(invoice_number="MO-INV-3", customer_name="Paid Co", invoice_date=t.isoformat(), due_date=t.isoformat(), total=99, amount_due=0))
        db.add(SageBillDB(bill_key="v|MO-B1", bill_number="MO-B1", vendor_name="We Owe Ltd", bill_date=t.isoformat(), due_date=(t - timedelta(days=2)).isoformat(), amount=700, amount_due=700))
        db.commit()
    ref, po = _setup()
    purchase_orders.mark_sent_by_hand(po["id"], "phone", None, "", BOSS)                      # the deposit becomes due: a vendor payment we owe
    out = client.get("/api/v1/money/owed", headers=H("MANAGER")).json()
    cu = out["customers_owe_us"]
    names = {i["what"]: i for i in cu["items"]}
    assert "Invoice MO-INV-3" not in names and names["Invoice MO-INV-1"]["overdue"] and names["Invoice MO-INV-1"]["days_overdue"] == 10 and names["Invoice MO-INV-1"]["amount"] == 400.0
    assert names["Invoice MO-INV-2"]["due_this_week"] and cu["overdue_count"] >= 1 and cu["due_this_week_count"] >= 1
    vendors = {i["what"]: i for i in out["we_owe_vendors"]["items"]}
    assert vendors["Bill MO-B1"]["overdue"] and any(i["who"] == "Hand Vendor Ltd" for i in out["we_owe_vendors"]["items"])
    assert out["text"].startswith("Customers owe us")
    assert client.get("/api/v1/money/owed", headers=H("OPERATOR")).status_code == 403
    assert client.get("/api/v1/money/owed", headers=H("VIEWER")).status_code == 403


def test_a_sent_po_with_no_payment_plan_still_owes_its_total_and_says_so(client, auth_enforced):
    from app.models.db_models import PaymentScheduleDB, PurchaseOrderDB

    ref, po = _setup()
    with SessionLocal() as db:
        row = db.get(PurchaseOrderDB, po["id"])
        row.status = "SENT"
        row.lines = [{"description": "Pipe", "quantity": 2, "unit_cost": "150.00"}]
        for s in db.query(PaymentScheduleDB).filter(PaymentScheduleDB.po_id == po["id"]):
            db.delete(s)
        db.commit()
    out = client.get("/api/v1/money/owed", headers=H("MANAGER")).json()["we_owe_vendors"]
    mine = [i for i in out["items"] if i.get("po_id") == po["id"]]
    assert mine and mine[0]["no_payment_plan"] is True and mine[0]["amount"] == 300.0 and "no payment plan" in mine[0]["what"] and out["no_payment_plan_count"] >= 1
    assert client.get("/api/v1/money/owed", headers=H("OPERATOR")).status_code == 403
