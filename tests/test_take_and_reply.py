"""Take it and reply: claim + customer draft in one call. Temp DB; nothing is sent."""
import uuid

from app.services.coordination import rfqs
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS


def H(email, role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def _rfq(email="quotes@tr-customer.test", customer=None):
    d = {"customer": customer or "Reply Co", "subject": f"tr part {uuid.uuid4().hex[:6]}", "items": [{"description": "Plate", "quantity": 2}]}
    if email:
        d["contact_email"] = email
    return rfqs.create(d, BOSS, announce=False)


def test_take_and_reply_claims_and_drafts_to_the_customer(client, auth_enforced):
    r = _rfq()
    a = "tr-a@alliedweldingsystems.com"
    out = client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H(a)).json()
    assert out["claimed"] and out["drafted"] and out["to"] == ["quotes@tr-customer.test"]
    assert out["subject"] == f"Your quote request {r['number']}" and out["draft_version"] and out["audience"] == "customer"
    assert rfqs.get(r["number"])["owner_email"] == a
    again = client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H(a))
    assert again.status_code == 200 and again.json()["claimed"]
    assert client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H("tr-b@alliedweldingsystems.com")).status_code == 409
    assert client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H("tr-v@alliedweldingsystems.com", "VIEWER")).status_code == 403


def test_no_address_still_claims(client, auth_enforced):
    r = _rfq(email=None, customer=f"No Address Co {uuid.uuid4().hex[:6]}")      # a customer with no address saved anywhere
    out = client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H("tr-c@alliedweldingsystems.com")).json()
    assert out["claimed"] and out["needs_address"] and not out["drafted"]
