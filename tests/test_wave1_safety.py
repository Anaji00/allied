"""Wave 1 safety: one guard for anything going to a vendor or forwarder, the same customer PO twice, and draft edits that know when they are stale. Temporary database; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services import outbound_guard
from app.services.assistant import agent
from app.services.assistant.tools import TOOLS
from tests.conftest import staff_token

USER = {"email": "ops.w1@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = "Owens Corning Insulating Systems Canada LP"


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR", email=None):
    return {"Authorization": "Bearer " + staff_token(email or USER["email"] if role == "OPERATOR" else (email or f"w1-{role.lower()}@alliedweldingsystems.com"), role)}


# --------------------------------------------------------------------------------------------------------------------------------------------------------- A1 the guard
@pytest.mark.parametrize("aud", ["vendor", "forwarder"])
def test_a_draft_for_a_vendor_or_forwarder_that_names_the_customer_is_never_made_nor_sent(aud):
    args = {"to": "someone@elsewhere.test", "subject": "Freight", "body": f"This is for {CUSTOMER}, please quote.", "_audience": aud}
    with pytest.raises(ValueError, match="names the customer"):
        agent._propose(TOOLS["send_email"], args, USER)
    with pytest.raises(ValueError, match="draft was not sent"):
        TOOLS["send_email"].run(args, USER)


def test_the_customers_name_hidden_in_an_attachment_name_or_split_up_is_caught_too():
    for text in ("Owens   Corning", "O w e n s - C o r n i n g", "owens​corning"):
        assert outbound_guard.problems({"to": "a@b.test", "subject": "x", "body": text, "_audience": "vendor"})
    assert outbound_guard.problems({"to": "a@b.test", "subject": "x", "body": "ok", "_audience": "vendor", "_attachments": [{"name": "Owens Corning PO.pdf"}]})


def test_an_internal_or_customer_draft_is_not_touched_and_a_clean_vendor_draft_passes():
    assert outbound_guard.problems({"to": "a@alliedweldingsystems.com", "subject": "x", "body": CUSTOMER, "_audience": "internal"}) == []
    assert outbound_guard.problems({"to": "buyer@customer.test", "subject": "x", "body": CUSTOMER, "_audience": "customer"}) == []
    assert outbound_guard.problems({"to": "a@b.test", "subject": "Quote request", "body": "Please quote 4 plates.", "_audience": "vendor"}) == []


def test_a_drawing_for_a_vendor_must_pass_the_redaction_check_at_the_guard(monkeypatch):
    from app.services import redaction

    monkeypatch.setattr(redaction, "vendor_block", lambda fid: "Drawing 5 is not a verified redacted copy." if fid == 5 else None)
    base = {"to": "a@b.test", "subject": "x", "body": "ok", "_audience": "vendor"}
    assert outbound_guard.problems({**base, "_attach": [{"type": "design_file", "id": 5, "name": "d.pdf"}]}) == ["Drawing 5 is not a verified redacted copy."]
    assert outbound_guard.problems({**base, "_attach": [{"type": "design_file", "id": 6, "name": "d.pdf"}, {"type": "payment_doc", "id": 5, "name": "wire.pdf"}]}) == []


def test_a_vendor_address_alone_makes_it_a_vendor_draft_for_the_guard():
    assert outbound_guard.audience_of({"to": "dparker@nibrockinc.com"}) == "vendor"
    assert outbound_guard.audience_of({"to": "someone@nowhere.test"}) == "" and outbound_guard.audience_of({"to": "x@y.test", "_audience": "Forwarder"}) == "forwarder"


# --------------------------------------------------------------------------------------------------------------------------------------------------------- A3 the same customer PO twice
def test_the_same_customer_po_twice_is_a_409_naming_the_order_that_exists(client):
    body = {"customer_name": "Owens Corning", "customer_po_number": f"PO-W1-{uuid.uuid4().hex[:6]}", "shipping_address": "1 Plant Rd, Waxahachie, TX 75165",
            "line_items": [{"raw_item_text": "AR400 wear plate", "quantity": "1", "unit_price": "0"}]}
    first = client.post("/api/v1/orders/process", json=body, headers=H("MANAGER"))
    assert first.status_code == 200, first.text
    so = first.json()["sales_order_number"]
    second = client.post("/api/v1/orders/process", json=body, headers=H("MANAGER"))
    assert second.status_code == 409 and so in second.json()["detail"] and "already processed" in second.json()["detail"]


# --------------------------------------------------------------------------------------------------------------------------------------------------------- A4 draft versions
def _draft(body="Hello"):
    return agent._propose(TOOLS["send_email"], {"to": "friend@elsewhere.test", "subject": "Hi", "body": body, "_audience": "internal"}, USER)["id"]


def _version(client, aid):
    return next(a for a in client.get("/api/v1/assistant/actions", headers=H("OPERATOR")).json()["actions"] if a["id"] == aid)["version"]


def test_an_edit_made_from_an_old_copy_is_refused_with_409_and_a_current_copy_is_accepted(client):
    aid = _draft()
    v1 = _version(client, aid)
    ok = client.patch(f"/api/v1/assistant/actions/{aid}", json={"changes": {"body": "Hello again"}, "version": v1}, headers=H("OPERATOR"))
    assert ok.status_code == 200 and ok.json()["version"] != v1
    stale = client.patch(f"/api/v1/assistant/actions/{aid}", json={"changes": {"body": "Overwrites the newer text"}, "version": v1}, headers=H("OPERATOR"))
    assert stale.status_code == 409 and "changed after you opened it" in stale.json()["detail"]
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, aid).args["body"] == "Hello again"
    assert client.patch(f"/api/v1/assistant/actions/{aid}", json={"changes": {"body": "No version given"}}, headers=H("OPERATOR")).status_code == 428      # the version is required: 428 tells the screen to send it


def test_sending_a_draft_that_changed_since_it_was_read_is_refused_and_the_batch_lists_who_and_what(client):
    a, b = _draft("one"), _draft("two")
    va, vb = _version(client, a), _version(client, b)
    client.patch(f"/api/v1/assistant/actions/{b}", json={"changes": {"body": "two, edited by someone else"}, "version": vb}, headers=H("OPERATOR"))
    stale = client.post(f"/api/v1/assistant/actions/{b}", json={"confirm": False, "version": vb}, headers=H("OPERATOR"))
    assert stale.status_code == 409
    done = client.post("/api/v1/assistant/actions/batch", json={"ids": [a, b], "confirm": False, "versions": {a: va, b: vb}}, headers=H("OPERATOR")).json()
    by = {r["id"]: r for r in done["results"]}
    assert by[a]["status"] == "CANCELLED" and by[a]["to"] == "friend@elsewhere.test" and by[a]["subject"] == "Hi" and by[a]["attachments"] == []
    assert by[b]["status"] == "SKIPPED" and "changed after you opened it" in by[b]["error"] and by[b]["to"] == "friend@elsewhere.test"
