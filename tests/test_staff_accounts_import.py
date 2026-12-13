"""Bring in staff LOGIN accounts from a pasted list (invented people only): preview then confirm; duplicates refused; roles checked; the admin warning; no password shown or stored plain; nothing sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB, UserDB
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"sai-{role.lower()}@alliedweldingsystems.com", role)}


def _post(client, text, role="ADMIN", commit=False):
    return client.post("/api/v1/auth/users/import", json={"text": text, "commit": commit}, headers=H(role))


def test_preview_then_confirm_makes_only_new_valid_people_with_no_usable_password(client):
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        db.add(UserDB(email=f"have-{t}@alliedweldingsystems.com", hashed_password="x", full_name="Already Here", role="OPERATOR", facility="HQ"))
        db.commit()
    text = (f"name,email,role\nDana Buyer,dana-{t}@alliedweldingsystems.com,operator\nLee Wong,lee-{t}@alliedweldingsystems.com,viewer\nOld Person,have-{t}@alliedweldingsystems.com,viewer\n"
            f"Bad Role,bad-{t}@alliedweldingsystems.com,wizard\nNo Mail,not-an-email,viewer\nDana Again,dana-{t}@alliedweldingsystems.com,viewer")
    pre = _post(client, text).json()
    assert pre["committed"] is False and [p["email"] for p in pre["new"]] == [f"dana-{t}@alliedweldingsystems.com", f"lee-{t}@alliedweldingsystems.com"] and pre["new"][0]["role"] == "OPERATOR"
    why = {r["email"]: r["why"] for r in pre["refused"] if r["email"]}
    assert "already has an account" in why[f"have-{t}@alliedweldingsystems.com"] and "role must be" in why[f"bad-{t}@alliedweldingsystems.com"] and "listed twice" in why[f"dana-{t}@alliedweldingsystems.com"]
    assert any("valid work email" in r["why"] for r in pre["refused"]) and pre["passwords_set"] is False and "Nothing was sent" in pre["message"]
    with SessionLocal() as db:
        assert db.query(UserDB).filter(UserDB.email == f"dana-{t}@alliedweldingsystems.com").count() == 0                     # a preview creates nothing
    done = _post(client, text, commit=True).json()
    assert done["committed"] is True and len(done["created"]) == 2 and "password" not in str(done).replace("passwords_set", "").replace("No password", "").lower().replace("first password", "").replace("set each person's first password", "")
    with SessionLocal() as db:
        u = db.query(UserDB).filter(UserDB.email == f"dana-{t}@alliedweldingsystems.com").first()
        assert u.role == "OPERATOR" and u.is_active and u.hashed_password and u.hashed_password != "x" and len(u.hashed_password) > 30      # hashed, random, never shown
        assert db.query(UserDB).filter(UserDB.email == f"have-{t}@alliedweldingsystems.com").first().full_name == "Already Here"       # never changed
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "STAFF_ACCOUNT_IMPORTED", AuditLogDB.resource_id == f"dana-{t}@alliedweldingsystems.com").count() == 1
    again = _post(client, text, commit=True).json()
    assert again["committed"] is False and again["new"] == []


def test_nobody_can_sign_in_with_a_guessed_password_and_the_response_holds_no_secret(client):
    t = uuid.uuid4().hex[:6]
    r = _post(client, f"Sam Ops,sam-{t}@alliedweldingsystems.com,operator", commit=True)
    assert r.status_code == 200 and "$2" not in r.text
    for guess in ("password", "Password1!", "changeme", ""):
        assert client.post("/api/v1/auth/login", json={"email": f"sam-{t}@alliedweldingsystems.com", "password": guess}).status_code in (401, 403, 422)


def test_a_manager_adds_viewers_and_operators_only_and_an_admin_row_needs_an_administrator(client):
    t = uuid.uuid4().hex[:6]
    text = f"A One,a1-{t}@alliedweldingsystems.com,viewer\nB Two,b2-{t}@alliedweldingsystems.com,operator\nC Three,c3-{t}@alliedweldingsystems.com,manager\nD Four,d4-{t}@alliedweldingsystems.com,admin"
    pre = _post(client, text, role="MANAGER").json()
    assert [p["role"] for p in pre["new"]] == ["VIEWER", "OPERATOR"]
    assert {r["email"]: r["why"] for r in pre["refused"]}[f"d4-{t}@alliedweldingsystems.com"] == "Only an administrator can bring in an administrator."
    assert "bring in a manager" in {r["email"]: r["why"] for r in pre["refused"]}[f"c3-{t}@alliedweldingsystems.com"]
    assert _post(client, text, role="OPERATOR").status_code == 403 and _post(client, text, role="VIEWER").status_code == 403
    assert client.post("/api/v1/auth/users/import", json={"text": text}).status_code in (401, 403)
    adm = _post(client, text, role="ADMIN").json()
    assert [p["role"] for p in adm["new"]] == ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


def test_more_administrators_than_the_expected_count_is_warned_about(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "EXPECTED_ADMIN_COUNT", 2)
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_NAMES", "Athish and Doug")
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        n_admins = db.query(UserDB).filter(UserDB.role == "ADMIN", UserDB.is_active.is_(True)).count()
    text = "\n".join(f"Admin {i},ad{i}-{t}@alliedweldingsystems.com,admin" for i in range(3))
    pre = _post(client, text).json()
    assert pre["admins_after"] == n_admins + 3 and pre["warnings"] and "expects 2 (Athish and Doug)" in pre["warnings"][0]
    one = _post(client, f"Solo,solo-{t}@alliedweldingsystems.com,viewer").json()
    assert one["warnings"] == [] or one["admins_after"] > 2


def test_the_default_expected_admin_count_is_three_with_karissa_and_the_names_are_a_setting(client, monkeypatch):
    from app.config import settings

    assert settings.EXPECTED_ADMIN_COUNT == 3 and "Karissa" in settings.EXPECTED_ADMIN_NAMES
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_COUNT", 1000)
    t = uuid.uuid4().hex[:6]
    pre = _post(client, f"Admin X,adx-{t}@alliedweldingsystems.com,admin").json()
    assert pre["warnings"] == []
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_COUNT", 1)
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_NAMES", "")
    pre = _post(client, f"Admin Y,ady-{t}@alliedweldingsystems.com,admin").json()
    assert pre["warnings"] and "expects 1." in pre["warnings"][0]


def test_loose_lines_and_empty_input(client):
    t = uuid.uuid4().hex[:6]
    pre = _post(client, f"Dana Buyer <loose-{t}@alliedweldingsystems.com>, operator\n\n").json()
    assert pre["new"] == [{"line": 1, "name": "Dana Buyer", "email": f"loose-{t}@alliedweldingsystems.com", "role": "OPERATOR"}]
    assert _post(client, "   ").json()["new"] == []
