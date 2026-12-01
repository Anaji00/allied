"""Wave 4: the unbilled-work queue and cash in against cash out per job. Temporary database; read only."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import (JobDB, OrderDB, PaymentScheduleDB, PaymentTrancheDB, PurchaseOrderDB, SageInvoiceDB, SagePaymentDB, ShipmentDB, VendorPaymentDB)
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER"):
    return {"Authorization": "Bearer " + staff_token(f"w4b-{role.lower()}@alliedweldingsystems.com", role)}


def _delivered_job(tag):
    so = "9" + str(uuid.uuid4().int)[:5]
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"B{tag}", customer_po_number=f"CPB{tag}", sales_order_number=so, customer_id=f"C{tag}", customer_name=f"Bill Co {tag}", total_revenue=5000, total_expense=3000,
                       gross_margin_pct=40, line_items=[], status="SHIPPED"))
        j = JobDB(ref=f"JOB-W4B-{tag}", title="plates", customer=f"Bill Co {tag}", sales_order_number=so)
        db.add(j)
        db.commit()
        return j.id, so


def test_a_delivered_job_with_no_invoice_is_queued_and_an_invoice_takes_it_off(client):
    tag = uuid.uuid4().hex[:6]
    jid, so = _delivered_job(tag)
    got = client.get("/api/v1/billing/unbilled", headers=H("OPERATOR")).json()
    row = next(i for i in got["items"] if i["job_ref"] == f"JOB-W4B-{tag}")
    assert row["amount_to_bill"] is None and "shipped" in row["why"]                      # an operator sees no amount
    mgr = next(i for i in client.get("/api/v1/billing/unbilled", headers=H("MANAGER")).json()["items"] if i["job_ref"] == f"JOB-W4B-{tag}")
    assert mgr["amount_to_bill"] == "5000.00"
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV{tag}", invoice_date="2026-11-01", sales_order=so, total=5000, amount_due=5000))
        db.commit()
    assert not any(i["job_ref"] == f"JOB-W4B-{tag}" for i in client.get("/api/v1/billing/unbilled", headers=H("MANAGER")).json()["items"])


def test_a_job_not_delivered_is_not_in_the_queue(client):
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        so = "7" + str(uuid.uuid4().int)[:5]
        db.add(OrderDB(order_id=f"N{tag}", customer_po_number=f"CPN{tag}", sales_order_number=so, customer_id=f"C{tag}", customer_name="Not Yet", total_revenue=10, total_expense=5, gross_margin_pct=50, line_items=[], status="RECEIVED"))
        db.add(JobDB(ref=f"JOB-W4N-{tag}", title="x", customer="Not Yet", sales_order_number=so))
        db.commit()
    assert not any(i["job_ref"] == f"JOB-W4N-{tag}" for i in client.get("/api/v1/billing/unbilled", headers=H("MANAGER")).json()["items"])


def test_cash_in_against_cash_out_is_manager_only_and_adds_up(client):
    tag = uuid.uuid4().hex[:6]
    jid, so = _delivered_job(tag)
    with SessionLocal() as db:
        po = PurchaseOrderDB(job_id=jid, po_number=f"PO{tag}", vendor=f"V{tag}", lines=[{"description": "plate", "quantity": 2, "unit_cost": 600, "amount": 1200}], status="SENT")
        db.add(po)
        db.flush()
        sch = PaymentScheduleDB(po_id=po.id, job_id=jid, vendor=po.vendor, currency="USD", total=1200, terms_code="50/50", status="ACTIVE")
        db.add(sch)
        db.flush()
        tr = PaymentTrancheDB(schedule_id=sch.id, seq=1, percent=50, amount=600, trigger="PO_ISSUED", status="PAID")
        db.add(tr)
        db.flush()
        db.add(VendorPaymentDB(tranche_id=tr.id, idem_key=f"k{tag}", paid_on="2026-11-02", amount=600, currency="USD"))
        db.add(SageInvoiceDB(invoice_number=f"INV{tag}", invoice_date="2026-11-01", sales_order=so, total=5000, amount_due=3000))
        db.add(SagePaymentDB(pay_key=f"p{tag}", payment_date="2026-11-10", invoice_number=f"INV{tag}", amount=2000))
        db.commit()
    assert client.get("/api/v1/billing/cash", headers=H("OPERATOR")).status_code == 403
    row = client.get("/api/v1/billing/cash", params={"job": f"JOB-W4B-{tag}"}, headers=H("MANAGER")).json()["items"][0]
    assert (row["invoiced"], row["cash_in"], row["still_owed_by_customer"]) == ("5000.00", "2000.00", "3000.00")
    assert (row["vendor_committed"], row["cash_out"], row["still_to_pay_vendors"], row["net_cash"]) == ("1200.00", "600.00", "600.00", "1400.00")


# ------------------------------------------------------------------------------------------------------------------------------------------------ tariff table loader
CSV = "category,hs_code,country,rate_percent,effective_from,note\nSteel plate {t},7208.51,CN,25,2026-01-01,from the owner's sheet\nFlanges {t},,,7.5,2026-01-01,\n"


def test_a_tariff_csv_is_checked_first_then_loaded_all_or_nothing_and_a_repeat_adds_nothing(client):
    tag = uuid.uuid4().hex[:6]
    text = CSV.format(t=tag)
    assert client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": text}, headers=H("OPERATOR")).status_code == 403
    chk = client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": text}, headers=H("MANAGER")).json()
    assert chk["would_add"] == 2 and chk["committed"] is False
    rates = lambda: [r for r in client.get("/api/v1/landed-cost/tariffs", headers=H("MANAGER")).json()["rates"] if tag in r["category"]]      # noqa: E731
    assert rates() == []                                                                      # checking wrote nothing
    bad = client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": text + f"Bad {tag},,,abc,2026-01-01,\n", "commit": True}, headers=H("MANAGER"))
    assert bad.status_code == 422 and "Line 4" in bad.json()["detail"] and rates() == []        # one bad line: nothing loaded
    ok = client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": text, "commit": True}, headers=H("MANAGER")).json()
    assert ok["committed"] and len(rates()) == 2
    again = client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": text, "commit": True}, headers=H("MANAGER")).json()
    assert again["would_add"] == 0 and again["already_there"] == 2 and len(rates()) == 2
    assert client.post("/api/v1/landed-cost/tariffs/import", json={"csv_text": "nothing here"}, headers=H("MANAGER")).status_code == 422
