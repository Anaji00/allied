"""The per-job checklist in Allied's order, and the customer-PO-before-vendor-PO gate (manager may override with a written reason, audited). Temp DB only; nothing is sent."""
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB, JobDB
from app.services.coordination import jobs, purchase_orders, rfqs
from tests.test_adversary_po import BOSS
from tests.test_po_sent_by_hand import OP, _setup


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)


def _job_with_draft_po():
    r = rfqs.create({"customer": "Gate Co", "subject": f"gate {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    jobs.approve_design(j["ref"], BOSS)
    po = purchase_orders.create(j["ref"], "Gate Vendor Ltd", OP, lines=[{"description": "liner", "quantity": 2, "unit_cost": 100, "revision": "A"}])
    return j, po


def _steps(ref):
    return {s["key"]: s for s in jobs.get(ref)["checklist"]}


def test_checklist_is_in_karissas_order_and_locks_the_po_until_the_customer_po():
    j, po = _job_with_draft_po()
    cl = jobs.get(j["ref"])["checklist"]
    assert [s["key"] for s in cl] == ["ask_vendors", "vendor_prices", "freight_quote", "quote_sheet", "customer_quote", "packing_list", "sales_order", "purchase_order", "order_info_sheet", "track_in_monday"]
    assert all(s["state"] in ("done", "ready", "locked", "skipped") for s in cl)
    st = {s["key"]: s for s in cl}
    assert st["purchase_order"]["state"] == "locked" and "customer's PO" in st["purchase_order"]["why"]
    assert st["purchase_order"]["ask_a_manager"]["who"] and st["purchase_order"]["override"]["needs_input"] == ["override_reason"]
    assert st["packing_list"]["state"] == "locked" and st["sales_order"]["state"] == "locked" and st["order_info_sheet"]["state"] == "locked"


def test_a_manager_cannot_approve_the_vendor_po_without_the_customer_po_or_a_reason():
    j, po = _job_with_draft_po()
    with pytest.raises(jobs.JobError, match="customer's PO"):
        purchase_orders.approve(po["id"], BOSS)
    with pytest.raises(jobs.JobError, match="customer's PO"):
        purchase_orders.approve(po["id"], BOSS, "no")                                      # too short to be a reason


def test_a_manager_may_override_with_a_written_reason_and_it_is_audited():
    j, po = _job_with_draft_po()
    out = purchase_orders.approve(po["id"], BOSS, "Customer confirmed by phone, PO follows Monday")
    assert out["status"] == "APPROVED"
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.action == "PO_APPROVED_WITHOUT_CUSTOMER_PO").all()
    assert any(str(po["id"]) in (r.resource_id or "") or "Customer confirmed" in (r.detail or "") for r in rows)
    assert _steps(j["ref"])["purchase_order"]["state"] in ("ready", "done")


def test_with_the_customer_po_in_the_gate_is_open_and_sales_steps_are_ready():
    j, po = _job_with_draft_po()
    with SessionLocal() as db:
        db.get(JobDB, j["id"]).sales_order_number = "SO-GATE-1"
        db.commit()
    purchase_orders.approve(po["id"], BOSS)                                                  # no override needed
    st = _steps(j["ref"])
    assert st["sales_order"]["state"] == "done" and st["packing_list"]["state"] == "ready" and st["customer_quote"]["state"] == "done"


def test_when_the_po_is_marked_sent_the_order_info_sheet_is_the_ready_next_step(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, po = _setup()                                                                       # approved PO (gate is open there only with a reason: use the service default below)
    purchase_orders.mark_sent_by_hand(po["id"], "phone", None, "", BOSS)
    job = jobs.get(ref)
    st = {s["key"]: s for s in job["checklist"]}
    assert st["purchase_order"]["state"] == "done" and st["order_info_sheet"]["state"] == "ready" and st["order_info_sheet"]["action"]["path"].endswith("/sales-order/sheet.pdf")
    assert any(s["key"] == "order_info_sheet" for s in job["next_steps"])


def test_the_approve_route_wants_a_reason_without_the_customer_po(client, auth_enforced):
    from tests.test_money_owed import H

    j, po = _job_with_draft_po()
    r = client.post(f"/api/v1/purchase-orders/{po['id']}/approve", json={}, headers=H("MANAGER"))
    assert r.status_code == 400 and "customer's PO" in r.text
    assert client.post(f"/api/v1/purchase-orders/{po['id']}/approve", json={"override_reason": "Phone OK from the buyer"}, headers=H("MANAGER")).status_code == 200
    j2, po2 = _job_with_draft_po()
    assert client.post(f"/api/v1/purchase-orders/{po2['id']}/approve", json={"override_reason": "x" * 20}, headers=H("OPERATOR")).status_code == 403


def test_admin_health_lists_jobs_the_gate_would_block():
    from app.services import admin_health

    j, po = _job_with_draft_po()
    h = admin_health.health()
    rows = [i for grp in (h.get("groups") or []) for i in grp.get("items", [])] if h.get("groups") else h.get("items", [])
    gate = next(i for i in rows if i["key"] == "customer_po_gate")
    assert gate["tone"] == "amber" and j["ref"] in gate["text"] and "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO" in gate["fix"]


def test_the_override_names_the_po_and_the_info_sheet_says_since_when(monkeypatch):
    j, po = _job_with_draft_po()
    st = _steps(j["ref"])["purchase_order"]
    o = st["override"]
    assert o["po_id"] == po["id"] and o["path"] == f"/api/v1/purchase-orders/{po['id']}/approve" and o["body"] == {"override_reason": ""} and o["needs_reason"] is True and len(st["overrides"]) == 1
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, po2 = _setup()
    purchase_orders.mark_sent_by_hand(po2["id"], "phone", None, "", BOSS)
    info = {s["key"]: s for s in jobs.get(ref)["checklist"]}["order_info_sheet"]
    assert info["state"] == "ready" and info["ready_since"]


def test_the_early_steps_ask_vendors_vendor_prices_freight_with_skipped_and_reasons(monkeypatch):
    from app.services import vendor_price_request as vpr

    r = rfqs.create({"customer": "Early Co", "subject": f"early {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    st = _steps(j["ref"])
    assert st["ask_vendors"]["state"] == "ready" and st["ask_vendors"]["action"]["path"] == "/api/v1/vendor-price-requests"
    assert st["vendor_prices"]["state"] == "locked" and st["freight_quote"]["state"] == "locked"
    monkeypatch.setattr(vpr, "_master_email", lambda name: "sales@early-vendor.example.test")
    out = vpr.drafts(j["ref"], [{"vendor": "Kiln Works Ltd", "email": "sales@early-vendor.example.test"}], "", BOSS)
    assert len(out["drafted"]) == 1, out
    st = _steps(j["ref"])
    assert st["ask_vendors"]["state"] == "done" and "1 request" in st["ask_vendors"]["why"]
    assert st["vendor_prices"]["state"] == "ready" and st["vendor_prices"]["action"]["path"] == f"/api/v1/jobs/{j['ref']}/vendor-quotes" and st["vendor_prices"]["action"]["read_ai"]["path"].endswith("read-vendor-quote-ai")
    jobs.record_vendor_quote(j["ref"], "Kiln Works Ltd", {"total": "1000", "currency": "USD"}, OP)
    st = _steps(j["ref"])
    assert st["vendor_prices"]["state"] == "done" and st["freight_quote"]["state"] == "ready"
    # a job whose customer already ordered, with nothing asked: the early steps are skipped with a reason
    from app.models.db_models import JobDocumentDB

    r2 = rfqs.create({"customer": "Early Co", "subject": f"early2 {uuid.uuid4().hex[:5]}", "items": [{"description": "bolt", "quantity": 2}]}, OP, announce=False)
    j2 = jobs.from_rfq(r2["id"], OP)
    with SessionLocal() as db:
        db.add(JobDocumentDB(job_id=j2["id"], kind="customer_po", label="PO", page_from=1, page_to=1, fields={"po_number": "X1"}, source_sha="x" * 8, confirmed_by="t@x.test"))
        db.commit()
    st = _steps(j2["ref"])
    assert st["ask_vendors"]["state"] == "skipped" and "order is already in" in st["ask_vendors"]["why"] and st["vendor_prices"]["state"] == "skipped" and st["freight_quote"]["state"] == "skipped"


def test_steps_total_leaves_out_skipped_steps_and_freight_action_is_returned_when_ready():
    from app.services import time_saved

    cl = [{"key": "a", "state": "done"}, {"key": "b", "state": "skipped"}, {"key": "c", "state": "ready"}]
    t = time_saved.for_checklist(cl)
    assert t["steps_total"] == 2 and t["steps_prepared"] == 1 and t["steps_by_hand"] == 1 and "(1 of 2 steps)" in t["text"]



def test_quote_sheet_is_locked_until_a_vendor_price_and_monday_is_skipped_when_off():
    import uuid

    from app.config import settings
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    r = rfqs.create({"customer": f"Lock Co {uuid.uuid4().hex[:5]}", "subject": "lock", "items": [{"description": "Plate", "quantity": 1}]}, BOSS, announce=False)
    ref = jobs.from_rfq(r["id"], BOSS)["ref"]
    steps = {s["key"]: s for s in jobs.get(ref)["checklist"]}
    assert steps["quote_sheet"]["state"] == "locked" and "vendor price" in steps["quote_sheet"]["why"] and steps["quote_sheet"]["action"] is None
    if settings.MONDAY_SIMULATION_MODE:
        assert steps["track_in_monday"]["state"] == "skipped" and "monday is off" in steps["track_in_monday"]["why"]
    jobs.record_vendor_quote(ref, "Lock Vendor", {"total": "100", "lead_time": "3 weeks", "currency": "USD"}, BOSS)
    steps = {s["key"]: s for s in jobs.get(ref)["checklist"]}
    assert steps["quote_sheet"]["state"] == "ready" and steps["quote_sheet"]["action"]["path"] == f"/jobs/{ref}?tab=pricing"


def test_a_vendor_price_of_zero_does_not_unlock_the_quote_sheet():
    import uuid

    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    ref = jobs.from_rfq(rfqs.create({"customer": f"Zero Co {uuid.uuid4().hex[:5]}", "subject": "zero", "items": []}, BOSS, announce=False)["id"], BOSS)["ref"]
    jobs.record_vendor_quote(ref, f"Zero Vendor {uuid.uuid4().hex[:4]}", {"total": "0", "currency": "USD"}, BOSS)
    step = lambda: next(s for s in jobs.get(ref)["checklist"] if s["key"] == "quote_sheet")  # noqa: E731
    assert step()["state"] == "locked"
    jobs.record_vendor_quote(ref, f"Real Vendor {uuid.uuid4().hex[:4]}", {"total": "100.00", "currency": "USD"}, BOSS)
    assert step()["state"] == "ready"
