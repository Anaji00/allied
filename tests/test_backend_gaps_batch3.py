"""Gap list, batch 3: account_id on the Vendors screen rows, past vendor prices skip lines with no price, and a typed email for a vendor that is not on the list is never used (the skipped row says how to fix it).
Temporary database; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import PurchaseOrderDB, VendorJobDB
from tests.conftest import staff_token

BOSS = {"email": "boss.b3@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"gap3-{role.lower()}@alliedweldingsystems.com", role)}


def test_vendor_rows_carry_the_account_id_of_the_company_page_or_null(client, monkeypatch):
    tag = uuid.uuid4().hex[:5]
    listed, unlisted = f"Zibo Works {tag}", f"Nobody Metals {tag}"
    monkeypatch.setitem(get_entity_matcher().vendors_cache, f"V-{tag}", {"vendor_name": listed, "email": f"q@zibo-{tag}.test", "phone": ""})
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor=listed, description="plates", po_number=f"P{tag}"))
        db.add(VendorJobDB(vendor=unlisted.upper(), description="bars", po_number=f"Q{tag}"))
        db.commit()
    data = client.get("/api/v1/vendors", headers=H("VIEWER")).json()
    by = {j["vendor"]: j for j in data["jobs"]}
    assert by[listed]["account_id"] == f"vendor:V-{tag}" and by[unlisted.upper()]["account_id"] is None
    assert client.get(f"/api/v1/accounts/{by[listed]['account_id']}", headers=H()).status_code == 200
    card = next(v for v in data["vendors"] if v["vendor"] == listed)
    assert card["account_id"] == f"vendor:V-{tag}"


def test_past_vendor_prices_skip_lines_with_no_price_and_show_real_ones_to_managers_only(client):
    from app.services.coordination import jobs, rfqs

    tag = uuid.uuid4().hex[:5]
    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test"}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    item = f"UNIQUEPART{tag}"
    with SessionLocal() as db:
        db.add(PurchaseOrderDB(job_id=j["id"], vendor=f"Draft Vendor {tag}", status="DRAFT", lines=[{"description": item, "quantity": 10, "unit_cost": None}]))
        db.add(PurchaseOrderDB(job_id=j["id"], vendor=f"Zero Vendor {tag}", status="DRAFT", lines=[{"description": item, "quantity": 10, "unit_cost": "0"}]))
        db.add(PurchaseOrderDB(job_id=j["id"], vendor=f"Priced Vendor {tag}", status="SENT", po_number=f"P{tag}", lines=[{"description": item, "quantity": 5, "unit_cost": "12.50"}]))
        db.commit()
    mg = client.get("/api/v1/lookup/repeat-orders", params={"item": item}, headers=H("MANAGER")).json()
    vendors = [p["vendor"] for p in mg["past_vendor_prices"]]
    assert vendors == [f"Priced Vendor {tag}"]
    op = client.get("/api/v1/lookup/repeat-orders", params={"item": item}, headers=H("OPERATOR")).json()
    assert op["past_vendor_prices"] is None


def test_a_typed_email_for_a_vendor_not_on_the_list_is_never_used_and_the_row_says_how_to_fix_it(monkeypatch):
    from app.services import vendor_price_request as vpr
    from app.services.coordination import jobs, rfqs

    tag = uuid.uuid4().hex[:5]
    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test", "items": [{"description": "Liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    monkeypatch.setattr(vpr, "_master_email", lambda name: "")
    out = vpr.drafts(j["ref"], [{"vendor": f"Zibo Works {tag}", "email": f"typed@zibo-{tag}.test"}], "", BOSS)
    assert out["drafted"] == [] and out["skipped"][0]["fix"] == "add_vendor_contact" and out["skipped"][0]["typed_email"] == f"typed@zibo-{tag}.test"
    assert "not in the vendor list" in out["skipped"][0]["reason"]


# ----------------------------------------------------------------------------------------------- GET /boards last_changed_at (stored data only; null when unknown)

def test_board_rows_carry_last_changed_at_from_stored_data_and_null_when_nothing_is_known(client):
    from datetime import datetime, timezone

    from app.models.db_models import MondayChangeDB, MondayEventDB, MondayItemStateDB
    from app.services.coordination import boards

    bare, rich = str(uuid.uuid4().int % 10**9), str(uuid.uuid4().int % 10**9)
    with boards._lock:
        boards._mirror[bare] = {"board_id": bare, "name": "Bare board", "role": "reference", "read_at": "now", "groups": [], "columns": [], "items": [{"id": "1", "name": "x", "created_at": None, "values": {}}]}
        boards._mirror[rich] = {"board_id": rich, "name": "Rich board", "role": "reference", "read_at": "now", "groups": [], "columns": [],
                                "items": [{"id": "1", "name": "a", "created_at": "2026-01-05T10:00:00Z", "values": {}}, {"id": "2", "name": "b", "created_at": "2026-03-01T09:00:00Z", "values": {}}]}
    rows = {r["board_id"]: r for r in client.get("/api/v1/boards", headers=H("VIEWER")).json()}
    assert rows[bare]["last_changed_at"] is None and rows[bare]["last_changed_from"] is None                    # nothing stored: unknown, never invented
    assert rows[rich]["last_changed_at"].startswith("2026-03-01T09:00:00") and rows[rich]["last_changed_from"] == "an item was created"
    with SessionLocal() as db:
        db.add(MondayItemStateDB(item_id=f"i{rich}", board_id=rich, label="Working", item_name="b", seen_at=datetime(2026, 5, 1, tzinfo=timezone.utc), changed_at=datetime(2026, 5, 2, 12, tzinfo=timezone.utc)))
        db.add(MondayEventDB(dedup_key=f"e{rich}", board_id=rich, item_id="1", payload={}, received_at=datetime(2026, 6, 3, tzinfo=timezone.utc)))
        db.add(MondayChangeDB(kind="update_columns", board_id=rich, item_id="1", payload={}, summary="x", created_at=datetime(2026, 4, 1, tzinfo=timezone.utc)))
        db.commit()
    again = {r["board_id"]: r for r in client.get("/api/v1/boards", headers=H("VIEWER")).json()}
    assert again[rich]["last_changed_at"].startswith("2026-06-03") and again[rich]["last_changed_from"] == "monday sent a change"
    assert "last_changed_at" in next(r for r in again.values() if r.get("role") == "jobs")
    with boards._lock:
        boards._mirror.pop(bare, None)
        boards._mirror.pop(rich, None)


# ----------------------------------------------------------------------------------------------- GET /jobs/{ref} fulfilment_path

def _job_with_shipments(tag, pipelines):
    from app.models.db_models import ShipmentPipelineDB
    from app.services.coordination import jobs, purchase_orders, rfqs, shipments

    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test", "items": [{"description": "Liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    for n, pipe in enumerate(pipelines):
        with SessionLocal() as db:
            db.add(PurchaseOrderDB(job_id=j["id"], vendor=f"V{n} {tag}", po_number=f"{tag}{n}", status="SENT", lines=[]))
            db.commit()
        s = shipments.create({"reference": f"PO {tag}{n}", "mode": "SEA", "forwarder": "F", "container_no": f"FULU{tag[:4].upper()}{n}", "origin": "A", "destination": "B"}, BOSS)
        if pipe:
            with SessionLocal() as db:
                db.add(ShipmentPipelineDB(shipment_id=s["id"], pipeline=pipe))
                db.commit()
    return j["ref"]


def test_a_job_shows_its_fulfilment_path_from_its_shipments_and_null_when_unknown_or_mixed(client):
    tag = uuid.uuid4().hex[:5]
    one = _job_with_shipments(tag, ["US_MOUNTAIN_MOVERS", "US_MOUNTAIN_MOVERS"])
    none = _job_with_shipments(tag + "n", [])
    unset = _job_with_shipments(tag + "u", [None])
    mixed = _job_with_shipments(tag + "m", ["US_OFFICE_PARCEL", "CN_FREIGHT_FORWARDER"])
    get = lambda ref: client.get(f"/api/v1/jobs/{ref}", headers=H("OPERATOR")).json()
    assert get(one)["fulfilment_path"] == "US_MOUNTAIN_MOVERS" and get(one)["fulfilment_path_note"] is None
    assert get(none)["fulfilment_path"] is None and get(unset)["fulfilment_path"] is None
    m = get(mixed)
    assert m["fulfilment_path"] is None and "different routes" in m["fulfilment_path_note"] and "CN_FREIGHT_FORWARDER" in m["fulfilment_path_note"]
