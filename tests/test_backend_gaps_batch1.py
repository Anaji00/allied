"""Backend gap list, batch 1: the packing-slip reason text and the follow-up draft that says plainly what is missing. Temporary database; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, ShipmentDB, VendorContactDB
from app.services.coordination import shipments
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"gap1-{role.lower()}@alliedweldingsystems.com", role)}


def _ship(forwarder):
    tag = uuid.uuid4().hex[:5]
    s = shipments.create({"reference": f"PO {tag}", "mode": "SEA", "forwarder": forwarder, "container_no": f"GAPU{tag[:4].upper()}1", "origin": "Qingdao", "destination": "Houston, TX"}, {"email": "g@alliedweldingsystems.com", "role": "MANAGER"})
    with SessionLocal() as db:
        db.get(ShipmentDB, s["id"]).status = "DELIVERED"
        db.commit()
    return s["id"], tag


def _contact(company, email):
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Pat", company=company, email=email))
        db.commit()


def test_the_slip_note_says_why_there_is_no_slip():
    from app.api.v1.endpoints.orders import _slip_note

    assert "ready to ship" in _slip_note("PROCESSING")
    assert "documents tab" in _slip_note("DELIVERED")
    assert "fix the order's problem" in _slip_note("SAGE_ERROR")
    assert _slip_note(None)


def test_the_listing_says_what_is_missing_for_the_forwarders_address(client):
    tag = uuid.uuid4().hex[:6]
    none_id, _ = _ship(f"Nobody Freight {tag}")
    ok_name, two_name = f"Good Freight {tag}", f"Twin Freight {tag}"
    ok_id, _ = _ship(ok_name)
    two_id, _ = _ship(two_name)
    blank_id, _ = _ship(None)
    _contact(ok_name, f"ops@good-{tag}.test")
    _contact(two_name, f"a@twin-{tag}.test")
    _contact(two_name, f"b@twin-{tag}.test")
    items = {i["shipment_id"]: i for i in client.get("/api/v1/follow-ups/logistics", headers=H()).json()["items"]}
    assert items[ok_id]["forwarder_email"] == f"ops@good-{tag}.test" and items[ok_id]["forwarder_email_note"] is None
    assert "no email on file" in items[none_id]["forwarder_email_note"].lower() and items[none_id]["forwarder_email"] is None
    assert "more than one different email" in items[two_id]["forwarder_email_note"] and items[two_id]["forwarder_email"] is None
    assert "no forwarder named" in items[blank_id]["forwarder_email_note"]


def test_a_draft_with_no_address_uses_the_one_on_file_or_says_what_is_missing(client):
    tag = uuid.uuid4().hex[:6]
    name = f"Fill Freight {tag}"
    have_id, _ = _ship(name)
    miss_id, _ = _ship(f"Missing Freight {tag}")
    _contact(name, f"ops@fill-{tag}.test")
    ok = client.post(f"/api/v1/follow-ups/logistics/{have_id}/draft", json={"kind": "pod"}, headers=H())
    assert ok.status_code == 200 and ok.json()["to"] == f"ops@fill-{tag}.test"
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, ok.json()["action_id"]).status == "PENDING"
    bad = client.post(f"/api/v1/follow-ups/logistics/{miss_id}/draft", json={"kind": "pod"}, headers=H())
    assert bad.status_code == 422 and "no email on file" in bad.json()["detail"].lower()
    typed = client.post(f"/api/v1/follow-ups/logistics/{miss_id}/draft", json={"kind": "pod", "to": f"typed@x-{tag}.test"}, headers=H())
    assert typed.status_code == 200 and typed.json()["to"] == f"typed@x-{tag}.test"
