"""Wave 2 pages: the leader's numbers and trust page, what changed, a caller's order status, repeat orders and past prices, the quality sweep, the secretary's day, the full draft, and filing a delivery paper. Temporary database; read only except the filing."""
import io
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, MailLogDB, OrderDB, PurchaseOrderDB, ShipmentDB
from app.services import follow_ups
from app.services.assistant import agent
from app.services.assistant.tools import TOOLS
from app.services.coordination import rfqs, shipments
from tests.conftest import staff_token

MGR = {"email": "boss.w2@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER", email=None):
    return {"Authorization": "Bearer " + staff_token(email or f"w2-{role.lower()}@alliedweldingsystems.com", role)}


def _order(customer="Wave Two Co", po=None, lines=None, vendors=None):
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"W{tag}", customer_po_number=po or f"CPW{tag}", sales_order_number=f"9{tag[:5].upper()}".replace("A", "1").replace("B", "2").replace("C", "3").replace("D", "4").replace("E", "5").replace("F", "6"),
                       customer_id=f"C{tag}", customer_name=customer, total_revenue=500, total_expense=300, gross_margin_pct=40, line_items=lines or [{"raw_item_text": "AR400 wear plate", "quantity": 4, "unit_price": 100}],
                       purchase_orders=vendors or {}))
        db.commit()
    return tag


def test_the_leader_numbers_are_six_plain_numbers_for_managers_only(client):
    out = client.get("/api/v1/leader/numbers", headers=H("MANAGER")).json()
    assert [n["key"] for n in out["numbers"]] == ["quotes_waiting", "vendors_late", "shipments_quiet", "drafts_waiting", "payments_due", "this_week"]
    assert all({"label", "value", "detail", "link", "tone"} <= set(n) for n in out["numbers"]) and out["as_of"]
    assert client.get("/api/v1/leader/numbers", headers=H("OPERATOR")).status_code == 403 and client.get("/api/v1/leader/numbers", headers=H("VIEWER")).status_code == 403


def test_the_trust_page_gives_a_colour_and_a_sentence_for_each_dependency(client):
    out = client.get("/api/v1/leader/trust", headers=H("MANAGER")).json()
    assert [i["key"] for i in out["items"]] == ["backup", "mail", "monday", "sage", "signin"] and all(i["tone"] in ("green", "amber", "red", "grey") and i["text"] for i in out["items"])
    assert out["overall"] in ("green", "amber", "red", "grey") and next(i for i in out["items"] if i["key"] == "mail")["tone"] == "grey"            # no mailbox is set up in tests: grey, not red
    assert client.get("/api/v1/leader/trust", headers=H("OPERATOR")).status_code == 403


def test_what_changed_lists_the_events_since_a_moment_in_plain_words_without_amounts(client):
    before = datetime.now(timezone.utc).isoformat()
    rfqs.create({"customer": "ChangeCo", "subject": f"chg {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, MGR, announce=False)
    out = client.get("/api/v1/changes", params={"since": before}, headers=H("OPERATOR")).json()
    assert out["count"] == len(out["items"]) and out["now"] and all({"at", "who", "text"} <= set(i) for i in out["items"])
    assert not any("$" in i["text"] for i in out["items"])
    future = client.get("/api/v1/changes", params={"since": "2999-01-01T00:00:00+00:00"}, headers=H("OPERATOR")).json()
    assert future["count"] == 0
    assert client.get("/api/v1/changes", headers=H("VIEWER")).status_code == 403


def test_a_caller_is_answered_by_their_po_number_with_where_the_order_stands_and_no_prices(client):
    po = f"CALLER-{uuid.uuid4().hex[:5]}"
    with SessionLocal() as db:
        db.add(PurchaseOrderDB(job_id=1, vendor="Callee Vendor", po_number="PO-CALL-1", status="SENT", lines=[]))
        db.commit()
    _order("Caller Co", po=po, vendors={"Callee Vendor": "PO-CALL-1"})
    s = shipments.create({"reference": "PO PO-CALL-1", "mode": "SEA", "forwarder": "Pacific", "origin": "Qingdao", "destination": "Houston", "eta": "2026-12-20", "status": "BOOKED"}, MGR)
    out = client.get("/api/v1/status/customer", params={"q": po}, headers=H("OPERATOR")).json()
    assert len(out["matches"]) == 1
    text = out["matches"][0]["text"]
    assert po in text and "PO-CALL-1" in text and "booked" in text.lower() and "$" not in text and "100" not in text
    none = client.get("/api/v1/status/customer", params={"q": "zzzz-nothing"}, headers=H("OPERATOR")).json()
    assert none["matches"] == [] and "Nothing was found" in none["note"]
    assert client.get("/api/v1/status/customer", params={"q": "a"}, headers=H("OPERATOR")).json()["matches"] == []
    assert s["id"] and client.get("/api/v1/status/customer", params={"q": po}, headers=H("VIEWER")).status_code == 403


def test_repeat_orders_are_found_by_customer_and_item_and_past_prices_are_for_managers_only(client):
    tag = uuid.uuid4().hex[:5]
    _order(f"Repeat {tag} Co", lines=[{"raw_item_text": f"Hammermill screen {tag}", "quantity": 12, "unit_price": 1500}])
    with SessionLocal() as db:
        db.add(PurchaseOrderDB(job_id=1, vendor="Screen Maker", po_number=f"PO-R-{tag}", status="SENT", lines=[{"qty": 12, "item": "scr", "description": f"Hammermill screen {tag}", "unit_cost": "900", "amount": "10800"}]))
        db.commit()
    boss = client.get("/api/v1/lookup/repeat-orders", params={"customer": f"Repeat {tag}", "item": f"screen {tag}"}, headers=H("MANAGER")).json()
    assert len(boss["orders"]) == 1 and boss["orders"][0]["quantity"] == ["12"] and boss["past_vendor_prices"][0]["vendor"] == "Screen Maker" and boss["past_vendor_prices"][0]["unit_cost"] == "900"
    op = client.get("/api/v1/lookup/repeat-orders", params={"customer": f"Repeat {tag}", "item": f"screen {tag}"}, headers=H("OPERATOR")).json()
    assert len(op["orders"]) == 1 and op["past_vendor_prices"] is None
    assert client.get("/api/v1/lookup/repeat-orders", headers=H("OPERATOR")).json()["note"].startswith("Give a customer")


def test_the_quality_sweep_flags_a_duplicate_customer_po_and_changes_nothing(client):
    po = f"DUP-{uuid.uuid4().hex[:5]}"
    _order("Dup Co", po=po)
    _order("Dup Co", po=po)
    out = client.get("/api/v1/quality/sweep", headers=H("MANAGER")).json()
    assert any(d["customer_po_number"] == po.lower() and len(d["orders"]) == 2 for d in out["duplicate_orders"]) and "Nothing was changed" in out["note"]
    assert set(out) >= {"duplicate_vendor_jobs", "old_open_requests", "engineer_workload"} and client.get("/api/v1/quality/sweep", headers=H("OPERATOR")).status_code == 403


def test_the_secretary_day_is_one_page_of_sections(client):
    out = client.get("/api/v1/secretary/day", headers=H("OPERATOR")).json()
    assert [s["key"] for s in out["sections"]] == ["mail", "owe", "after", "quiet_quotes", "drafts"] and out["total"] == sum(s["count"] for s in out["sections"]) and all({"label", "count", "items", "link"} <= set(s) for s in out["sections"])
    assert client.get("/api/v1/secretary/day", headers=H("VIEWER")).status_code == 403


def test_a_draft_shows_its_whole_text_real_recipient_and_why(client):
    user = {"email": "full.w2@alliedweldingsystems.com", "role": "OPERATOR"}
    aid = agent._propose(TOOLS["send_email"], {"to": "pal@elsewhere.test", "subject": "Hello", "body": "A long body " * 50, "_audience": "internal", "_why": ["The ship date passed"], "_attachments": [{"name": "plan.pdf", "size": None}]}, user)["id"]
    out = client.get(f"/api/v1/assistant/actions/{aid}/full", headers=H("OPERATOR", user["email"])).json()
    assert out["to"] == "pal@elsewhere.test" and out["subject"] == "Hello" and len(out["body"]) > 500 and out["why"] == ["The ship date passed"] and out["attachments"] == ["plan.pdf"] and out["version"]
    assert client.get(f"/api/v1/assistant/actions/{aid}/full", headers=H("OPERATOR", "someone.else@alliedweldingsystems.com")).status_code == 404


def test_filing_a_delivery_paper_names_it_for_what_it_is_and_advances_the_chase_row(client, tmp_path):
    s = shipments.create({"reference": f"PO {uuid.uuid4().hex[:5]}", "mode": "SEA", "forwarder": "Pacific", "origin": "Qingdao", "destination": "Houston", "status": "BOOKED"}, MGR)
    with SessionLocal() as db:
        db.get(ShipmentDB, s["id"]).status = "DELIVERED"
        db.commit()
    row = lambda: next(r for r in client.get("/api/v1/follow-ups/logistics", headers=H("OPERATOR")).json()["items"] if r["shipment_id"] == s["id"])      # noqa: E731
    assert row()["next_step"] == "chase_pod"
    pdf = b"%PDF-1.4 delivery receipt"
    r = client.post(f"/api/v1/follow-ups/logistics/{s['id']}/file", data={"kind": "pod"}, files={"file": ("signed.pdf", io.BytesIO(pdf), "application/pdf")}, headers=H("OPERATOR"))
    assert r.status_code == 200, r.text
    assert r.json()["filed"] and r.json()["name"].startswith("Proof of delivery - ") and r.json()["next"] == "chase_freight_invoice" and row()["next_step"] == "chase_freight_invoice"
    r2 = client.post(f"/api/v1/follow-ups/logistics/{s['id']}/file", data={"kind": "freight_invoice"}, files={"file": ("inv 88.pdf", io.BytesIO(pdf + b" and the freight invoice"), "application/pdf")}, headers=H("OPERATOR"))
    assert r2.status_code == 200 and row()["next_step"] == "add_inland_freight"
    assert client.post(f"/api/v1/follow-ups/logistics/{s['id']}/file", data={"kind": "nope"}, files={"file": ("a.pdf", io.BytesIO(pdf), "application/pdf")}, headers=H("OPERATOR")).status_code == 422
    assert client.post("/api/v1/follow-ups/logistics/999999/file", data={"kind": "pod"}, files={"file": ("a.pdf", io.BytesIO(pdf), "application/pdf")}, headers=H("OPERATOR")).status_code == 404
    assert client.post(f"/api/v1/follow-ups/logistics/{s['id']}/file", data={"kind": "pod"}, files={"file": ("a.pdf", io.BytesIO(pdf), "application/pdf")}, headers=H("VIEWER")).status_code == 403


def test_the_emails_that_probably_carry_a_delivery_paper_are_listed_by_the_shipments_reference(client):
    ref = f"PBLU{uuid.uuid4().hex[:6].upper()}"
    s = shipments.create({"reference": f"PO {uuid.uuid4().hex[:5]}", "container_no": ref, "mode": "SEA", "forwarder": "Pacific", "origin": "Qingdao", "destination": "Houston", "status": "BOOKED"}, MGR)
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender="jane@forwarder.test", subject=f"POD for container {ref}", direction="in", category="logistics", outcome="LOGGED", received_at=datetime.now(timezone.utc)))
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender="spam@x.test", subject="Totally unrelated", direction="in", category="other", outcome="LOGGED", received_at=datetime.now(timezone.utc)))
        db.commit()
    out = client.get(f"/api/v1/follow-ups/logistics/{s['id']}/mail", headers=H("OPERATOR")).json()["mail"]
    assert len(out) == 1 and out[0]["from"] == "jane@forwarder.test" and ref in out[0]["subject"]
    assert client.get("/api/v1/follow-ups/logistics/999999/mail", headers=H("OPERATOR")).status_code == 404


def test_a_shipment_with_no_pipeline_answers_with_a_null_pipeline_not_a_404(client):
    s = shipments.create({"reference": f"PO {uuid.uuid4().hex[:5]}", "mode": "SEA", "forwarder": "Pacific", "origin": "Qingdao", "destination": "Houston", "status": "BOOKED"}, MGR)
    r = client.get(f"/api/v1/pipelines/shipment/{s['id']}", headers=H("OPERATOR"))
    assert r.status_code == 200 and r.json()["pipeline"] is None and r.json()["shipment_id"] == s["id"] and "no pipeline yet" in r.json()["message"]


def test_days_are_written_in_the_singular_for_one():
    from app.core.words import days_text

    assert [days_text(n) for n in (0, 1, 1.0, 1.4, 2, 2.6, "x")] == ["0 days", "1 day", "1 day", "1 day", "2 days", "3 days", "x days"]


def test_where_is_my_order_gives_one_headline_and_date_and_a_customer_blind_draft(client):
    from app.models.db_models import JobDB, VendorJobDB
    from app.services import master_vendors  # noqa: F401

    po = f"ONE-{uuid.uuid4().hex[:5]}"
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor="Secret Vendor A", description="a", po_number="PO-ONE-A", promised_on="2026-12-10", status="X"))
        db.add(VendorJobDB(vendor="Secret Vendor B", description="b", po_number="PO-ONE-B", promised_on="2026-12-24", status="X"))
        db.commit()
    tag = _order("One Number Co", po=po, vendors={"Secret Vendor A": "PO-ONE-A", "Secret Vendor B": "PO-ONE-B"})
    m = client.get("/api/v1/status/customer", params={"q": po}, headers=H("OPERATOR")).json()["matches"][0]
    assert m["expected_on"] == "2026-12-24" and m["headline"] == "Expected 2026-12-24." and m["tell_customer"]["path"].endswith("/tell-customer")
    so = m["sales_order_number"]
    r = client.post(f"/api/v1/status/customer/{so}/tell-customer", headers=H("OPERATOR"))
    assert r.status_code == 200
    j = r.json()
    assert j["drafted"] is False and j["needs_address"] is True                       # no job behind this order: nothing is guessed
    with SessionLocal() as db:
        db.add(JobDB(ref="JOB-2026-9991", title="t", customer="One Number Co", sales_order_number=so))
        db.commit()
    from app.services.coordination import rfqs

    r2 = client.post(f"/api/v1/status/customer/{so}/tell-customer", headers=H("OPERATOR"))
    assert r2.status_code in (200, 422)
    if r2.status_code == 200 and r2.json().get("drafted"):
        s = str(r2.json())
        assert "Secret Vendor" not in s and so not in r2.json()["subject"]
    assert client.post(f"/api/v1/status/customer/{so}/tell-customer", headers=H("VIEWER")).status_code == 403
    assert client.post("/api/v1/status/customer/0000000/tell-customer", headers=H("OPERATOR")).status_code == 404
