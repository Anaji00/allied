"""Duplicate check: candidates only, nothing merged, staff only. Temp DB."""
import uuid

from app.core.database import SessionLocal
from app.models.db_models import VendorContactDB
from app.services.coordination import rfqs
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def H(email, role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def _post(client, body, who=OP["email"]):
    return client.post("/api/v1/duplicates/check", json=body, headers=H(who))


def test_rfq_same_customer_open_request_is_found(client, auth_enforced):
    subj = "duplicate probe " + uuid.uuid4().hex[:6]
    r = rfqs.create({"customer": "Dupe Co", "subject": subj, "contact_email": "q@dupe-co.test", "items": [{"description": "Plate", "quantity": 1}]}, BOSS, announce=False)
    out = _post(client, {"kind": "rfq", "customer": "Dupe Co", "subject": subj}).json()
    assert out["merged"] is False and out["count"] >= 1
    assert out["candidates"][0]["id"] == r["number"] and {"id", "label", "why", "score", "link"} <= set(out["candidates"][0])
    assert "$" not in str(out)


def test_contact_by_email_and_nothing_found(client, auth_enforced):
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Pat Dupe", company="Dupe Metals", email="pat@dupe-metals.test", phone="+1 (555) 010-7788"))
        db.commit()
    hit = _post(client, {"kind": "contact", "email": "PAT@dupe-metals.test"}).json()
    assert hit["count"] == 1 and hit["candidates"][0]["why"] == "same email address"
    ph = _post(client, {"kind": "contact", "phone": "555-010-7788"}).json()
    assert ph["count"] == 1 and ph["candidates"][0]["why"] == "same phone number"
    none = _post(client, {"kind": "contact", "email": "nobody@nowhere-xyz.test"}).json()
    assert none["count"] == 0 and none["candidates"] == []


def test_validation_and_roles(client, auth_enforced):
    assert _post(client, {"kind": "banana", "name": "x"}).status_code == 422
    assert _post(client, {"kind": "customer"}).status_code == 422
    assert client.post("/api/v1/duplicates/check", json={"kind": "customer", "name": "x"}, headers=H("dup-v@alliedweldingsystems.com", "VIEWER")).status_code == 403
