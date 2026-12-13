"""Vendor name suggestions and the 'needs an address' draft answer. Temporary database and a temporary vendor list; nothing is sent."""
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from tests.test_ai_vendor_reply import H, _job


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def vendor_list(tmp_path, monkeypatch):
    p = tmp_path / "master_vendors.csv"
    p.write_text("vendor_id,vendor_name,email\nZIBO,Zibo Supereal Co.,sales@supereal-zibo.test\nNIB,Nibrock Inc,\nOTHER,Acme Steel,a@acme.test\n", encoding="utf-8")
    from app.core.container import get_entity_matcher

    m = get_entity_matcher()
    monkeypatch.setattr(settings, "MASTER_VENDORS_PATH", p)
    monkeypatch.setattr(m, "vendors_path", p, raising=False)
    monkeypatch.setattr(m, "vendors_cache", {"ZIBO": {"vendor_id": "ZIBO", "vendor_name": "Zibo Supereal Co.", "email": "sales@supereal-zibo.test"}, "NIB": {"vendor_id": "NIB", "vendor_name": "Nibrock Inc", "email": ""},
                                             "OTHER": {"vendor_id": "OTHER", "vendor_name": "Acme Steel", "email": "a@acme.test"}})
    return p


def test_a_similar_name_is_suggested(client, vendor_list):
    r = client.get("/api/v1/vendors/match", params={"name": "Zibo Works"}, headers=H())
    assert r.status_code == 200
    j = r.json()
    assert j["exact"] is False and j["suggestions"][0]["vendor_id"] == "ZIBO"
    assert all(s["vendor_id"] != "OTHER" for s in j["suggestions"])


def test_an_exact_name_is_exact(client, vendor_list):
    j = client.get("/api/v1/vendors/match", params={"name": "Acme Steel"}, headers=H()).json()
    assert j["exact"] is True and j["vendor_id"] == "OTHER"


def test_a_viewer_cannot_use_the_picker(client, vendor_list):
    assert client.get("/api/v1/vendors/match", params={"name": "Zibo"}, headers=H("VIEWER")).status_code == 403


def test_no_address_is_a_200_with_a_flag(client, vendor_list):
    jid = _job(vendor="Nibrock Inc", po="9300")
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "chase"}, headers=H())
    assert r.status_code == 200
    j = r.json()
    assert j["needs_address"] is True and j["drafted"] is False and j["vendor"] == "Nibrock Inc" and j["vendor_job_id"] == jid
    assert any(s["vendor_id"] == "NIB" for s in j["suggestions"])


def test_needs_address_carries_the_master_id_and_whether_this_person_can_save(client, vendor_list):
    jid = _job(vendor="Nibrock Inc", po="9301")
    op = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "chase"}, headers=H("OPERATOR")).json()
    mg = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "chase"}, headers=H("MANAGER")).json()
    assert op["vendor_id"] == "NIB" and op["can_save"] is False and mg["vendor_id"] == "NIB" and mg["can_save"] is True
    stranger = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": _job(vendor="Not Listed Ltd", po="9302"), "kind": "chase"}, headers=H("MANAGER")).json()
    assert stranger["vendor_id"] is None and stranger["can_save"] is False


def test_a_vendor_contact_with_an_address_goes_to_the_master_list_only_once_and_never_over_an_existing_one(client, vendor_list):
    r = client.post("/api/v1/vendor-contacts", json={"name": "Ann", "company": "Nibrock Inc", "email": "ann@nibrock.test"}, headers=H("MANAGER"))
    assert r.status_code == 201 and r.json()["saved_to_master"] is True and "master vendor list" in r.json()["address_note"]
    jid = _job(vendor="Nibrock Inc", po="9303")
    assert client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "chase"}, headers=H()).json().get("needs_address") is not True
    r2 = client.post("/api/v1/vendor-contacts", json={"name": "Bob", "company": "Nibrock Inc", "email": "bob@nibrock.test"}, headers=H("MANAGER"))
    assert r2.json()["saved_to_master"] is False
    assert "ann@nibrock.test" in vendor_list.read_text(encoding="utf-8") and "bob@nibrock.test" not in vendor_list.read_text(encoding="utf-8")
    assert client.post("/api/v1/vendor-contacts", json={"name": "Op", "company": "x"}, headers=H("OPERATOR")).status_code == 403


def test_chase_uses_the_address_typed_on_the_purchase_order_when_the_master_list_has_none(client, vendor_list):
    from app.core.database import SessionLocal
    from app.models.db_models import PurchaseOrderDB, VendorJobDB
    from app.services import master_vendors

    jid = _job(vendor="Nibrock Inc", po="9301")
    before = master_vendors.email_for("Nibrock Inc")
    with SessionLocal() as db:
        po = PurchaseOrderDB(job_id=1, po_number="9301", vendor="Nibrock Inc", vendor_email="orders@typed-on-po.test", lines=[], status="SENT")
        db.add(po)
        db.commit()
        db.get(VendorJobDB, jid).purchase_order_id = po.id
        db.commit()
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "chase"}, headers=H()).json()
    assert r["drafted"] is True and r["to"] == "orders@typed-on-po.test" and r["address_source"] == "purchase_order"
    assert master_vendors.email_for("Nibrock Inc") == before                          # the master list is untouched
