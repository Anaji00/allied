"""Paste a list of people into the staff contact list: preview first, commit only adds new people, nobody existing is changed, nothing is sent. Temporary database."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import StaffContactDB
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"sp-{role.lower()}@alliedweldingsystems.com", role)}


def test_preview_then_commit_adds_only_new_people_and_never_changes_an_existing_one(client):
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        db.add(StaffContactDB(email=f"old-{t}@alliedweldingsystems.com", name="Old Name", role_tag="leadership", channels=["email", "sms"]))
        db.commit()
    text = (f"Dana Buyer <dana-{t}@alliedweldingsystems.com>\nLee Wong, lee-{t}@alliedweldingsystems.com, +12055550100\nOld Person - old-{t}@alliedweldingsystems.com\n"
            f"no address here\ntwo-{t}@x.test and three-{t}@x.test\ndana-{t}@alliedweldingsystems.com\n\nbare-{t}@alliedweldingsystems.com")
    pre = client.post("/api/v1/alerts/contacts/paste", json={"text": text}, headers=H("MANAGER")).json()
    assert pre["committed"] is False and [p["email"] for p in pre["new"]] == [f"dana-{t}@alliedweldingsystems.com", f"lee-{t}@alliedweldingsystems.com", f"bare-{t}@alliedweldingsystems.com"]
    assert pre["new"][1]["phone"] == "+12055550100" and pre["new"][0]["name"] == "Dana Buyer"
    assert [e["email"] for e in pre["already_listed"]] == [f"old-{t}@alliedweldingsystems.com"] and len(pre["problems"]) == 3 and "Nothing was sent" in pre["message"]
    with SessionLocal() as db:
        assert db.get(StaffContactDB, f"dana-{t}@alliedweldingsystems.com") is None                      # a preview saves nothing
    done = client.post("/api/v1/alerts/contacts/paste", json={"text": text, "commit": True}, headers=H("MANAGER")).json()
    assert done["committed"] is True and len(done["new"]) == 3
    with SessionLocal() as db:
        d = db.get(StaffContactDB, f"dana-{t}@alliedweldingsystems.com")
        assert d.name == "Dana Buyer" and d.role_tag == "staff" and d.channels == ["email"] and d.active is True
        old = db.get(StaffContactDB, f"old-{t}@alliedweldingsystems.com")
        assert old.name == "Old Name" and old.role_tag == "leadership" and old.channels == ["email", "sms"]   # never changed
    again = client.post("/api/v1/alerts/contacts/paste", json={"text": text, "commit": True}, headers=H("MANAGER")).json()
    assert again["committed"] is False and again["new"] == []


def test_roles_and_empty_input(client):
    assert client.post("/api/v1/alerts/contacts/paste", json={"text": "a@b.test"}, headers=H("OPERATOR")).status_code == 403
    assert client.post("/api/v1/alerts/contacts/paste", json={"text": "a@b.test"}).status_code in (401, 403)
    empty = client.post("/api/v1/alerts/contacts/paste", json={"text": "  "}, headers=H("MANAGER")).json()
    assert empty["new"] == [] and empty["committed"] is False
