"""Wave 3: retire test records, the old-quote chase/close/keep choice, the defect log and the vendor-job dates. Temporary database; nothing is sent."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, JobDB, OrderDB, RfqDB
from app.services import sage_export_service
from app.services.coordination import jobs, rfqs, vendors
from tests.conftest import staff_token

BOSS = {"email": "boss.w3@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER"):
    return {"Authorization": "Bearer " + staff_token(f"w3-{role.lower()}@alliedweldingsystems.com", role)}


def _order(customer="Wave Three Co", po=None):
    tag = uuid.uuid4().hex[:6]
    so = f"8{tag[:5].upper()}".replace("A", "1").replace("B", "2").replace("C", "3").replace("D", "4").replace("E", "5").replace("F", "6")
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"X{tag}", customer_po_number=po or f"CPX{tag}", sales_order_number=so, customer_id=f"C{tag}", customer_name=customer, total_revenue=100, total_expense=50, gross_margin_pct=50, line_items=[]))
        db.commit()
    return so, tag


# ------------------------------------------------------------------------------------------------------------------------------------------------ retire
def test_a_manager_retires_an_order_it_leaves_the_list_and_the_sage_export_and_can_be_put_back(client):
    so, tag = _order()
    listed = lambda: [r["sales_order_number"] for r in client.get("/api/v1/orders", params={"q": tag}, headers=H("VIEWER")).json()["items"]]      # noqa: E731
    assert so in listed() and so in {o["sales_order_number"] for o in sage_export_service.sage_export_service._get_orders(only_new=True)}
    assert client.post("/api/v1/retire", json={"kind": "order", "ref": so, "reason": "test order"}, headers=H("OPERATOR")).status_code == 403
    assert client.post("/api/v1/retire", json={"kind": "order", "ref": so, "reason": "short"}, headers=H("MANAGER")).status_code == 422
    r = client.post("/api/v1/retire", json={"kind": "order", "ref": so, "reason": "made while trying the system"}, headers=H("MANAGER"))
    assert r.status_code == 200 and r.json()["retired"] is True
    assert so not in listed() and so not in {o["sales_order_number"] for o in sage_export_service.sage_export_service._get_orders(only_new=True)}
    assert client.post("/api/v1/retire", json={"kind": "order", "ref": so, "reason": "again and again"}, headers=H("MANAGER")).status_code == 409
    gone = client.get("/api/v1/retire", headers=H("MANAGER")).json()
    assert any(i["ref"] == so and i["reason"] == "made while trying the system" and i["retired_by"] for i in gone["items"])
    back = client.post("/api/v1/retire/undo", json={"kind": "order", "ref": so}, headers=H("MANAGER"))
    assert back.status_code == 200 and so in listed()
    assert client.post("/api/v1/retire/undo", json={"kind": "order", "ref": so}, headers=H("MANAGER")).status_code == 409
    with SessionLocal() as db:
        assert db.query(OrderDB).filter(OrderDB.sales_order_number == so).count() == 1                       # nothing was ever deleted


def test_requests_and_jobs_retire_too_and_unknown_things_are_refused_in_plain_words(client):
    r = rfqs.create({"customer": "Retire Co", "subject": f"test request {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    assert any(c["ref"] == r["number"] for c in client.get("/api/v1/retire/candidates", headers=H("MANAGER")).json()["items"])
    assert client.post("/api/v1/retire", json={"kind": "rfq", "ref": r["number"], "reason": "test"}, headers=H("MANAGER")).status_code == 422
    assert client.post("/api/v1/retire", json={"kind": "rfq", "ref": r["number"], "reason": "a test request, not real"}, headers=H("MANAGER")).status_code == 200
    assert r["number"] not in [x["number"] for x in rfqs.list_rfqs(open_only=False)]
    assert client.post("/api/v1/retire", json={"kind": "job", "ref": j["ref"], "reason": "a test job made from a test request"}, headers=H("MANAGER")).status_code == 200
    assert j["ref"] not in [x["ref"] for x in jobs.list_jobs(limit=500)["items"]]
    assert client.post("/api/v1/retire", json={"kind": "order", "ref": "NOPE-1", "reason": "does not exist"}, headers=H("MANAGER")).status_code == 404
    assert client.post("/api/v1/retire", json={"kind": "thing", "ref": "1", "reason": "not a kind"}, headers=H("MANAGER")).status_code == 422
    assert client.get("/api/v1/retire/candidates", headers=H("OPERATOR")).status_code == 403


# ------------------------------------------------------------------------------------------------------------------------------------------------ old quotes
def _quote(days_old, email="buyer@customer.test", amount="1500.00"):
    r = rfqs.create({"customer": "Quiet Co", "subject": f"quote {uuid.uuid4().hex[:5]}", "contact_email": email, "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    with SessionLocal() as db:
        row = db.get(RfqDB, r["id"])
        row.status, row.quoted_at, row.quote_number = "QUOTE_SENT", datetime.now(timezone.utc) - timedelta(days=days_old), f"Q{uuid.uuid4().hex[:4]}"
        row.quote_amount = amount
        db.commit()
    return r["id"], r["number"]


def test_old_quotes_are_listed_oldest_first_with_money_for_managers_only(client):
    old, n_old = _quote(80)
    new, _n = _quote(5)
    items = client.get("/api/v1/quotes/open", params={"older_than_days": 30}, headers=H("MANAGER")).json()["items"]
    mine = next(i for i in items if i["id"] == old)
    assert mine["age_days"] >= 80 and mine["total"] == "1500.00" and mine["customer"] == "Quiet Co" and new not in [i["id"] for i in items]
    op = next(i for i in client.get("/api/v1/quotes/open", params={"older_than_days": 30}, headers=H("OPERATOR")).json()["items"] if i["id"] == old)
    assert op["total"] is None
    assert client.get("/api/v1/quotes/open", headers=H("VIEWER")).status_code == 403


def test_chase_makes_a_draft_for_the_customer_and_records_the_choice_without_sending(client):
    qid, number = _quote(60)
    r = client.post(f"/api/v1/quotes/{qid}/chase", json={"note": "Happy to adjust the lead time."}, headers=H("OPERATOR"))
    assert r.status_code == 200 and r.json()["drafted"] and r.json()["to"] == "buyer@customer.test"
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, r.json()["action_id"])
        row = db.get(RfqDB, qid)
        assert a.status == "PENDING" and a.args["_audience"] == "customer" and "Happy to adjust" in a.args["body"] and "$" not in a.args["body"]
        assert row.followup_outcome == "CHASE_DRAFTED" and row.last_follow_up_at is None and row.status == "QUOTE_SENT"        # only a draft exists: not "chased" until the email is sent (tests/test_ai_old_quote_chase.py)
    none, _n = _quote(60, email="")
    assert client.post(f"/api/v1/quotes/{none}/chase", json={}, headers=H("OPERATOR")).status_code == 422


def test_close_needs_a_reason_and_closes_the_quote_as_lost_and_keep_hides_it_for_a_while(client):
    qid, number = _quote(70)
    assert client.post(f"/api/v1/quotes/{qid}/close", json={"reason": "no"}, headers=H("OPERATOR")).status_code == 422
    done = client.post(f"/api/v1/quotes/{qid}/close", json={"reason": "customer chose another supplier"}, headers=H("OPERATOR"))
    assert done.status_code == 200 and done.json()["closed"] is True
    with SessionLocal() as db:
        row = db.get(RfqDB, qid)
        assert row.status == "LOST" and row.followup_outcome == "CLOSED" and "another supplier" in (row.close_reason or "")
    assert client.post(f"/api/v1/quotes/{qid}/chase", json={}, headers=H("OPERATOR")).status_code == 409                    # a closed quote is not chased
    kid, _n = _quote(70)
    k = client.post(f"/api/v1/quotes/{kid}/keep", json={"days": 14, "note": "they said after the holidays"}, headers=H("OPERATOR"))
    assert k.status_code == 200 and k.json()["kept"] is True
    assert kid not in [i["id"] for i in client.get("/api/v1/quotes/open", headers=H("OPERATOR")).json()["items"]]
    shown = [i for i in client.get("/api/v1/quotes/open", params={"include_kept": True}, headers=H("OPERATOR")).json()["items"] if i["id"] == kid]
    assert shown and shown[0]["snoozed"] is True and shown[0]["outcome"] == "KEPT"
    for bad in ({"days": 0}, {"days": 500}, {"days": "x"}):
        assert client.post(f"/api/v1/quotes/{kid}/keep", json=bad, headers=H("OPERATOR")).status_code == 422


# ------------------------------------------------------------------------------------------------------------------------------------------------ defect log
def test_the_defect_remake_and_credit_log_records_fields_hides_amounts_from_non_managers_and_closes(client):
    r = client.post("/api/v1/quality-events", json={"kind": "defect", "description": "Hose liner cracked on arrival", "vendor": "Some Vendor", "customer": "Some Customer"}, headers=H("OPERATOR"))
    assert r.status_code == 201 and r.json()["kind"] == "DEFECT" and r.json()["status"] == "OPEN" and r.json()["amount"] is None
    assert client.post("/api/v1/quality-events", json={"kind": "credit", "description": "Credit for the cracked liner", "amount": "250.00"}, headers=H("OPERATOR")).status_code == 403
    c = client.post("/api/v1/quality-events", json={"kind": "credit", "description": "Credit for the cracked liner", "amount": "250.00"}, headers=H("MANAGER"))
    assert c.status_code == 201 and c.json()["amount"] == "250.00"
    seen = client.get("/api/v1/quality-events", headers=H("OPERATOR")).json()
    assert seen["open"] >= 2 and all(i["amount"] is None for i in seen["items"]) and any(i["amount"] == "250.00" for i in client.get("/api/v1/quality-events", headers=H("MANAGER")).json()["items"])
    done = client.post(f"/api/v1/quality-events/{r.json()['id']}/close", json={"outcome": "vendor remade it"}, headers=H("OPERATOR"))
    assert done.status_code == 200 and done.json()["status"] == "CLOSED" and done.json()["outcome"] == "vendor remade it"
    assert client.post(f"/api/v1/quality-events/{r.json()['id']}/close", json={"outcome": "again please"}, headers=H("OPERATOR")).status_code == 409
    for bad in ({"kind": "oops", "description": "x" * 20}, {"kind": "defect", "description": "short"}, {"kind": "defect", "description": "a long enough sentence", "job": "JOB-NOPE"}):
        assert client.post("/api/v1/quality-events", json=bad, headers=H("OPERATOR")).status_code in (404, 422)
    assert client.get("/api/v1/quality-events", params={"status": "closed", "kind": "defect"}, headers=H("OPERATOR")).json()["total"] >= 1
    assert client.get("/api/v1/quality-events", headers=H("VIEWER")).status_code == 403


# ------------------------------------------------------------------------------------------------------------------------------------------------ vendor-job dates
def test_a_vendor_job_holds_the_dates_the_board_kept_as_text_and_refuses_a_bad_one():
    line = vendors.create({"vendor": f"W3 Vendor {uuid.uuid4().hex[:4]}", "description": "plates", "po_number": f"W3-{uuid.uuid4().hex[:5]}", "ordered_on": "2026-11-01"}, BOSS)
    out = vendors.update(line["id"], {"po_received_on": "2026-11-03", "lead_start_on": "2026-11-10", "eta_on": "2026-12-20", "last_chased_on": "2026-11-20", "next_chase_on": "2026-11-27"}, BOSS)
    assert (out["po_received_on"], out["lead_start_on"], out["eta_on"], out["last_chased_on"], out["next_chase_on"]) == ("2026-11-03", "2026-11-10", "2026-12-20", "2026-11-20", "2026-11-27")
    with pytest.raises(ValueError):
        vendors.update(line["id"], {"eta_on": "not a date"}, BOSS)
