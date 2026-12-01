"""Karissa's follow-ups after a delivery: what is waiting (proof of delivery, freight invoice, inland freight) and the chase drafts. Temporary database; nothing is sent."""
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, ItemFileDB, ShipmentDB, ShipmentPipelineDB
from app.services.coordination import shipments
from tests.conftest import staff_token

MGR = {"email": "kar.follow@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"fu-{role.lower()}@alliedweldingsystems.com", role)}


def _ship(status="DELIVERED", ref=None):
    tag = uuid.uuid4().hex[:5]
    s = shipments.create({"reference": ref or f"PO {tag}", "mode": "SEA", "forwarder": "Pacific Bridge", "container_no": f"PBLU{tag[:4].upper()}1", "origin": "Qingdao", "destination": "Houston, TX", "status": "BOOKED"}, MGR)
    with SessionLocal() as db:
        row = db.get(ShipmentDB, s["id"])
        row.status = status
        db.commit()
    return s["id"], s["reference"]


def _file(ship_id, name):
    with SessionLocal() as db:
        db.add(ItemFileDB(item_type="shipment", item_ref=str(ship_id), filename=name, stored_path="x", size=1, sha256=uuid.uuid4().hex, content_type="application/pdf", uploaded_by="x"))
        db.commit()


def _row(client, sid):
    return next((r for r in client.get("/api/v1/follow-ups/logistics", headers=H()).json()["items"] if r["shipment_id"] == sid), None)


def test_a_delivered_shipment_waits_for_the_proof_of_delivery_then_the_freight_invoice_then_the_inland_freight(client):
    sid, ref = _ship()
    r = _row(client, sid)
    assert r["next_step"] == "chase_pod" and r["has_pod"] is False and r["reference"] == ref and r["days_since_delivery"] is not None and "proof of delivery" in r["next_step_text"]
    _file(sid, "Signed BOL 4411.pdf")
    assert _row(client, sid)["next_step"] == "chase_freight_invoice"
    _file(sid, "Pacific Bridge freight invoice 88.pdf")
    done = _row(client, sid)
    assert done["next_step"] == "add_inland_freight" and done["has_pod"] and done["has_freight_invoice"] and "inland freight" in done["next_step_text"]
    with SessionLocal() as db:
        db.add(ShipmentPipelineDB(shipment_id=sid, pipeline="CN_FREIGHT_FORWARDER", freight_populated_at=datetime.now(timezone.utc)))
        db.commit()
    assert _row(client, sid) is None                                                       # freight closed: nothing left to follow up


def test_only_delivered_shipments_listed_and_an_unrelated_file_name_does_not_count(client):
    moving, _r = _ship(status="IN_TRANSIT")
    sid, _r2 = _ship()
    _file(sid, "podium_photo.jpg")                                                         # contains "pod" inside a word: not a proof of delivery
    _file(sid, "drawing OC-12.pdf")
    assert _row(client, moving) is None
    r = _row(client, sid)
    assert r["has_pod"] is False and r["has_freight_invoice"] is False
    body = client.get("/api/v1/follow-ups/logistics", headers=H()).json()
    assert body["total"] == len(body["items"]) and set(body["counts"]) == {"chase_pod", "chase_freight_invoice", "add_inland_freight"}
    assert client.get("/api/v1/follow-ups/logistics", headers=H("VIEWER")).status_code == 403


def test_the_chase_draft_goes_to_the_forwarder_names_only_the_shipment_and_waits_for_a_person(client):
    sid, ref = _ship()
    out = client.post(f"/api/v1/follow-ups/logistics/{sid}/draft", json={"kind": "pod", "to": "jane@forwarder.test"}, headers=H())
    assert out.status_code == 200 and out.json()["drafted"] and out.json()["forwarder"] == "Pacific Bridge"
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, out.json()["action_id"])
        assert a.status == "PENDING" and a.args["to"] == "jane@forwarder.test" and a.args["_audience"] == "forwarder" and ref in a.args["subject"]
        assert "proof of delivery" in a.args["body"] and "$" not in a.args["body"]
    inv = client.post(f"/api/v1/follow-ups/logistics/{sid}/draft", json={"kind": "freight_invoice", "to": "jane@forwarder.test"}, headers=H())
    assert inv.status_code == 200 and "Freight invoice needed" in inv.json()["subject"]
    for body in ({"kind": "nope", "to": "jane@forwarder.test"}, {"kind": "pod", "to": "not-an-address"}, {"kind": "pod"}):
        assert client.post(f"/api/v1/follow-ups/logistics/{sid}/draft", json=body, headers=H()).status_code == 422
    assert client.post("/api/v1/follow-ups/logistics/999999/draft", json={"kind": "pod", "to": "a@b.test"}, headers=H()).status_code == 404
    assert client.post(f"/api/v1/follow-ups/logistics/{sid}/draft", json={"kind": "pod", "to": "a@b.test"}, headers=H("VIEWER")).status_code == 403


def test_the_forwarders_email_is_filled_only_when_the_contacts_list_has_exactly_one_for_that_company(client):
    from app.models.db_models import VendorContactDB

    sid, ref = _ship()
    assert _row(client, sid)["forwarder_email"] is None                                    # nobody is listed yet
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Jane", company="Pacific Bridge Logistics", email="Jane@PacificBridge.test", created_by="x"))
        db.commit()
    assert _row(client, sid)["forwarder_email"] is None                                    # "Pacific Bridge" is not "Pacific Bridge Logistics": whole names only
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Jane", company="Pacific Bridge", email="Jane@PacificBridge.test", created_by="x"))
        db.commit()
    assert _row(client, sid)["forwarder_email"] == "jane@pacificbridge.test"
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Bob", company="Pacific Bridge", email="bob@pacificbridge.test", created_by="x"))
        db.commit()
    assert _row(client, sid)["forwarder_email"] is None                                    # two different emails: not guessed
