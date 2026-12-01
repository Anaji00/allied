"""Sign-out ends the person's sessions on the server, and an idle manager is signed out. Temporary database."""
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core import security
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    security._last_active.clear()
    return TestClient(app, raise_server_exceptions=False)


def H(email, role):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def test_logging_out_ends_this_persons_sessions_on_the_server(client):
    import time

    h = H("leaver@alliedweldingsystems.com", "OPERATOR")
    assert client.get("/api/v1/orders", headers=h).status_code == 200
    time.sleep(1.1)                                                             # tokens are stamped to the second: a token made before the sign-out second is the one that dies
    out = client.post("/api/v1/auth/logout", headers=h)
    assert out.status_code == 200 and out.json()["ok"] is True
    again = client.get("/api/v1/orders", headers=h)
    assert again.status_code == 401 and "sessions were ended" in again.json()["detail"]
    fresh = H("leaver@alliedweldingsystems.com", "OPERATOR")                    # a new sign-in a moment later works
    assert client.get("/api/v1/orders", headers=fresh).status_code == 200


def test_an_idle_manager_is_signed_out_and_told_why_while_an_operator_is_not(client, monkeypatch):
    monkeypatch.setattr(settings, "MANAGER_IDLE_MINUTES", 10)
    now = {"t": 1000.0}
    monkeypatch.setattr(security, "_idle_clock", lambda: now["t"])
    boss, op = H("idle.boss@alliedweldingsystems.com", "MANAGER"), H("idle.op@alliedweldingsystems.com", "OPERATOR")
    assert client.get("/api/v1/orders", headers=boss).status_code == 200 and client.get("/api/v1/orders", headers=op).status_code == 200
    now["t"] += 9 * 60
    assert client.get("/api/v1/orders", headers=boss).status_code == 200                      # activity inside the limit keeps the session
    now["t"] += 11 * 60
    late = client.get("/api/v1/orders", headers=boss)
    assert late.status_code == 401 and "10 minutes without activity" in late.json()["detail"] and late.headers.get("X-Auth-Code") == "idle_signed_out"
    assert client.get("/api/v1/orders", headers=op).status_code == 200                       # an operator is not signed out for being idle


def test_the_idle_sign_out_can_be_switched_off(client, monkeypatch):
    monkeypatch.setattr(settings, "MANAGER_IDLE_MINUTES", 0)
    now = {"t": 1000.0}
    monkeypatch.setattr(security, "_idle_clock", lambda: now["t"])
    boss = H("noidle.boss@alliedweldingsystems.com", "ADMIN")
    client.get("/api/v1/orders", headers=boss)
    now["t"] += 24 * 3600
    assert client.get("/api/v1/orders", headers=boss).status_code == 200
