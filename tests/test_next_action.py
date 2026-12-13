"""Every kind of row carries ONE best `next_action` {label, method, path, body?, why, locked_reason}, role-filtered, draft-only for anything outbound. Temp DB only; nothing is sent."""
import pytest

from app.services import row_rules
from tests.conftest import staff_token

OP = {"email": "na-op@alliedweldingsystems.com", "role": "OPERATOR"}
MG = {"email": "na-mg@alliedweldingsystems.com", "role": "MANAGER"}
VW = {"email": "na-vw@alliedweldingsystems.com", "role": "VIEWER"}


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"na-{role.lower()}@alliedweldingsystems.com", role)}


def _shape(a):
    assert set(a) >= {"label", "method", "path", "why", "locked_reason"}
    assert a["why"]
    if a["locked_reason"]:
        assert a["method"] is None and a["path"] is None
    else:
        assert a["method"] and a["path"].startswith("/api/v1/")


def test_a_new_unowned_request_says_take_it_and_a_viewer_is_told_why_not():
    row = {"id": 5, "status": "NEW", "owner_email": None}
    a = row_rules.next_action("rfq", row, OP)
    _shape(a)
    assert a["label"] == "Take it" and a["body"] == {"field": "owner_email", "text": OP["email"]}
    v = row_rules.next_action("rfq", row, VW)
    _shape(v)
    assert v["locked_reason"]
    assert row_rules.next_action("rfq", {"id": 5, "status": "LOST"}, OP) is None
    assert row_rules.next_action("rfq", {"id": 5, "status": "OPEN", "owner_email": "x@y.z"}, OP)["label"] == "Make the job"
    assert row_rules.next_action("rfq", {"id": 5, "status": "OPEN", "owner_email": "x@y.z", "job_ref": "JOB-1"}, OP)["label"] == "Open the job"


def test_a_late_vendor_order_drafts_a_chase_and_never_sends():
    a = row_rules.next_action("vendor_job", {"id": 3, "state": "late", "next_step_suggested": "Ask the vendor for a new ship date."}, OP)
    _shape(a)
    assert a["path"].endswith("/ai/vendor-reply-draft") and a["body"] == {"vendor_job_id": 3, "kind": "chase"} and "new ship date" in a["why"]
    assert row_rules.next_action("vendor_job", {"id": 3, "state": "on_track"}, OP)["label"] == "Record a date or detail"
    assert row_rules.next_action("vendor_job", {"id": 3, "shipped_on": "2026-01-01"}, OP) is None


@pytest.mark.parametrize("role,label,locked", [(OP, "Approve the purchase order", True), (MG, "Approve the purchase order", False)])
def test_a_draft_po_needs_a_manager(role, label, locked):
    a = row_rules.next_action("po", {"id": 9, "status": "DRAFT"}, role)
    _shape(a)
    assert a["label"] == label and bool(a["locked_reason"]) is locked


def test_po_by_status_and_shipment_lead_customer_job():
    assert row_rules.next_action("po", {"id": 9, "status": "APPROVED"}, OP)["path"].endswith("/send")
    assert row_rules.next_action("po", {"id": 9, "status": "SENT"}, OP)["label"] == "Mark as acknowledged"
    assert row_rules.next_action("po", {"id": None, "status": "SENT"}, OP) is None
    ship = row_rules.next_action("shipment", {"id": 2, "status": "DELIVERED", "needs_pod": True}, OP)
    _shape(ship)
    assert ship["label"] == "File a delivery paper"
    assert row_rules.next_action("shipment", {"id": 2, "status": "DELIVERED"}, OP) is None
    assert row_rules.next_action("shipment", {"id": 2, "status": "IN_TRANSIT", "flags": ["ETA slipped"]}, OP)["why"] == "ETA slipped"
    lead = row_rules.next_action("lead", {"id": 4, "status": "Found"}, OP)
    _shape(lead)
    assert lead["label"] == "Draft outreach" and row_rules.next_action("lead", {"id": 4, "status": "Won"}, OP) is None
    cust = row_rules.next_action("record", {"kind": "customer", "id": 8, "ref": "C1"}, OP)
    _shape(cust)
    assert cust["label"] == "Open the company page"
    job = row_rules.next_action("job", {"ref": "JOB-1", "next_steps": [{"key": "approve_design", "text": "Approve the design."}]}, OP)
    _shape(job)
    assert job["key"] == "approve_design" and job["path"] == "/api/v1/jobs/JOB-1"                       # list rows point at the job page, which holds the versioned action


def test_the_lists_and_details_carry_next_action(client, auth_enforced):
    from tests.test_po_sent_by_hand import _setup

    ref, po = _setup()
    jobs_list = client.get("/api/v1/jobs", headers=H("MANAGER")).json()["items"]
    assert jobs_list and all("next_action" in j for j in jobs_list)
    detail = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    na = detail["next_action"]
    _shape(na)
    assert na["key"] == detail["next_steps"][0]["key"] and na["why"]
    pos = client.get("/api/v1/purchase-orders", headers=H("MANAGER")).json()
    mine = next(p for p in pos if p.get("purchase_order_id") == po["id"])
    assert mine["next_action"]["path"].endswith(f"/{po['id']}/send")
    assert client.get(f"/api/v1/purchase-orders/{po['id']}", headers=H("MANAGER")).json()["next_action"]["label"] == "Send the purchase order"
    assert client.get("/api/v1/rfqs", headers=H("OPERATOR")).status_code == 200
    rfqs = client.get("/api/v1/rfqs", headers=H("OPERATOR")).json()
    rows = rfqs["rfqs"] if isinstance(rfqs, dict) and "rfqs" in rfqs else rfqs.get("items", rfqs) if isinstance(rfqs, dict) else rfqs
    assert rows and all("next_action" in r for r in rows)


def test_making_lists_only_sent_purchase_orders_not_drafts():
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB
    from app.services import sailing_view
    from app.services.coordination import vendors
    from tests.test_adversary_po import BOSS as B, OP as O

    rows = {}
    for status, pid in (("DRAFT", 9101), ("SENT", 9102)):
        v = vendors.create({"vendor": f"Making {status} Ltd", "description": status, "po_number": f"MK-{status}", "mode": "TRUCK", "ordered_on": "2026-12-01", "promised_on": "2026-12-20"}, O)
        with SessionLocal() as db:
            db.get(VendorJobDB, v["id"]).purchase_order_id = pid
            db.commit()
        rows[status] = {"id": pid, "po_number": f"MK-{status}", "vendor": f"Making {status} Ltd", "status": status}
    out = sailing_view.for_job({"purchase_orders": list(rows.values())})
    assert [m["po_number"] for m in out] == ["MK-SENT"]
