"""The draft that hands the goods to the forwarder once the engineers approve the vendor's photos (Gate 2): PO number, which vendor has it, the packing list when there is one. Blocked until Gate 2 passes. Temporary database; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, JobDB, PurchaseOrderDB
from app.services import gates
from tests.conftest import staff_token

MGR = {"email": "mgr.hand@alliedweldingsystems.com", "role": "MANAGER"}
ENG = {"email": "athish.hand@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = "Zephyr Boilers Incorporated"


@pytest.fixture()
def client(auth_enforced, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "GATES_ENFORCED", True)
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", ENG["email"])
    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"ho-{role.lower()}@alliedweldingsystems.com", role)}


def _po(status="SENT", lines=True):
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        job = JobDB(ref=f"JOB-H-{tag}", title="t", customer=CUSTOMER)
        db.add(job)
        db.commit()
        po = PurchaseOrderDB(job_id=job.id, vendor=f"Nibrock, Inc. {tag}", po_number=f"PO{tag}", status=status, vendor_email="v@nibrock.test",
                             lines=[{"qty": 2, "item": "P1", "description": "plate", "unit_cost": "100", "amount": "200"}] if lines else [])
        db.add(po)
        db.commit()
        return job.id, po.id, tag


def _pass_gate_2(job_id, po_id):
    g1 = gates.request(job_id, 1, MGR, po_id)
    gates.decide(g1["id"], True, ENG)
    g2 = gates.request(job_id, 2, MGR, po_id)
    gates.decide(g2["id"], True, ENG)


BODY = {"forwarder_email": "jane@forwarder.test"}


def test_it_is_blocked_with_a_plain_sentence_until_gate_2_passes(client):
    job_id, po_id, tag = _po()
    r = client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id}, headers=H())
    assert r.status_code == 409 and "has not been approved" in r.json()["detail"]
    _pass_gate_2(job_id, po_id)
    ok = client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id}, headers=H())
    assert ok.status_code == 200 and ok.json()["drafted"] is True


def test_a_managers_written_override_opens_it_too(client):
    job_id, po_id, tag = _po()
    gates.override(job_id, 1, "customer approved the shop drawing in writing", MGR, po_id)
    gates.override(job_id, 2, "customer approved the photos by phone", MGR, po_id)
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id}, headers=H()).status_code == 200


def test_the_draft_names_the_po_and_the_vendor_attaches_the_packing_list_and_never_names_the_customer(client):
    job_id, po_id, tag = _po()
    _pass_gate_2(job_id, po_id)
    out = client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id, "note": "Pickup is easiest Tuesday."}, headers=H()).json()
    assert out["attached"] == [f"Packing list PO PO{tag}.pdf"] and out["subject"].startswith("Goods ready for pickup") and out["message"].startswith("Draft saved")
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, out["action_id"])
        body = a.args["body"]
        assert a.status == "PENDING" and a.args["_audience"] == "forwarder" and a.args["to"] == "jane@forwarder.test" and a.args["_attach"][0]["type"] == "packing_list"
        assert f"PO{tag}" in body and f"Nibrock, Inc. {tag}" in body and "photos" in body and "Packing list" not in body.split("attached")[0] and "Pickup is easiest Tuesday." in body
        assert CUSTOMER not in body and "Zephyr" not in a.args["subject"] and "$" not in body and "100" not in body


def test_with_no_packing_list_the_draft_says_so_and_attaches_nothing(client):
    job_id, po_id, tag = _po(lines=False)
    _pass_gate_2(job_id, po_id)
    out = client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id}, headers=H()).json()
    assert out["attached"] == []
    with SessionLocal() as db:
        assert "do not have a packing list" in db.get(AssistantActionDB, out["action_id"]).args["body"]


def test_bad_requests_are_refused_in_plain_words_and_for_the_right_roles(client):
    job_id, po_id, tag = _po()
    _pass_gate_2(job_id, po_id)
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={"po_id": po_id, "forwarder_email": "nope"}, headers=H()).status_code == 422
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id, "note": f"for {CUSTOMER}"}, headers=H()).status_code == 422
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": 999999}, headers=H()).status_code == 404
    _j, draft_po, _t = _po(status="DRAFT")
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": draft_po}, headers=H()).status_code == 409
    assert client.post("/api/v1/shipments/forwarder-handoff-draft", json={**BODY, "po_id": po_id}, headers=H("VIEWER")).status_code == 403
