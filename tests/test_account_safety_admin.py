"""Account safety and admin health. Temp DB; nothing is emailed or restored."""
from app.config import settings
from tests.conftest import staff_token

ADMIN = "as-admin@alliedweldingsystems.com"


def H(email, role):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def _make_user(client, email="as-new@alliedweldingsystems.com", pw="Start-Pass-2026!x"):
    r = client.post("/api/v1/auth/users", json={"email": email, "password": pw, "full_name": "New Person", "role": "OPERATOR", "facility": "HQ"}, headers=H(ADMIN, "ADMIN"))
    assert r.status_code == 200, r.text
    return email, pw


def test_first_sign_in_forces_a_password_change_then_clears(client, auth_enforced):
    email, pw = _make_user(client)
    login = client.post("/api/v1/auth/login", json={"email": email, "password": pw}).json()
    assert login["user"]["must_change_password"] is True
    h = {"Authorization": "Bearer " + login["access_token"]}
    blocked = client.get("/api/v1/today/brief", headers=h)
    assert blocked.status_code == 403 and blocked.headers.get("x-auth-code") == "must_change_password"
    body = blocked.json()
    assert body["code"] == "password_change_required" and "password" in body["message"].lower() and body["detail"] == body["message"]          # the screen can act on it: not "server unreachable"
    for path in ("/api/v1/my-day", "/api/v1/jobs", "/api/v1/contacts?kind=customer", "/api/v1/chase"):
        r = client.get(path, headers=h)
        assert r.status_code == 403 and r.json()["code"] == "password_change_required", path
    assert client.get("/api/v1/auth/profile", headers=h).json()["must_change_password"] is True
    ch = client.post("/api/v1/auth/change-password", json={"current_password": pw, "new_password": "My-Own-Pass-2026!y"}, headers=h)
    assert ch.status_code == 200, ch.text
    h2 = {"Authorization": "Bearer " + ch.json()["access_token"]}
    assert client.get("/api/v1/today/brief", headers=h2).status_code == 200


def test_admin_reset_shows_once_expires_and_ends_sessions(client, auth_enforced):
    email, pw = _make_user(client, "as-reset@alliedweldingsystems.com")
    old = client.post("/api/v1/auth/login", json={"email": email, "password": pw}).json()["access_token"]
    assert client.post(f"/api/v1/admin/accounts/{email}/reset-password", headers=H("as-op@alliedweldingsystems.com", "OPERATOR")).status_code == 403
    out = client.post(f"/api/v1/admin/accounts/{email}/reset-password", headers=H(ADMIN, "ADMIN")).json()
    assert out["shown_once"] and out["emailed"] is False and out["temporary_password"]
    assert client.get("/api/v1/auth/profile", headers={"Authorization": "Bearer " + old}).status_code == 401
    ok = client.post("/api/v1/auth/login", json={"email": email, "password": out["temporary_password"]})
    assert ok.status_code == 200 and ok.json()["user"]["must_change_password"] is True
    from app.services import account_safety

    account_safety.require_change(email, temporary=True, by=ADMIN, hours=-1)                       # the temporary password has run out
    assert client.post("/api/v1/auth/login", json={"email": email, "password": out["temporary_password"]}).status_code == 401
    assert client.post("/api/v1/admin/accounts/nobody@alliedweldingsystems.com/reset-password", headers=H(ADMIN, "ADMIN")).status_code == 404


def test_idle_setting_sessions_and_sign_everyone_out(client, auth_enforced):
    before = settings.MANAGER_IDLE_MINUTES
    try:
        assert client.put("/api/v1/admin/security/idle-timeout", json={"idle_minutes": 7}, headers=H(ADMIN, "ADMIN")).json()["idle_minutes"] == 7
        assert settings.MANAGER_IDLE_MINUTES == 7
        assert client.put("/api/v1/admin/security/idle-timeout", json={"idle_minutes": 3}, headers=H(ADMIN, "ADMIN")).status_code == 422
        assert client.get("/api/v1/admin/security", headers=H("as-m@alliedweldingsystems.com", "MANAGER")).status_code == 403
    finally:
        settings.MANAGER_IDLE_MINUTES = before
    email, pw = _make_user(client, "as-sess@alliedweldingsystems.com")
    client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    s = client.get("/api/v1/admin/sessions", headers=H(ADMIN, "ADMIN")).json()
    assert any(i["email"] == email for i in s["items"]) and "token" not in str(s).lower().replace("tokens", "")
    out = client.post("/api/v1/admin/sessions/sign-everyone-out", json={}, headers=H(ADMIN, "ADMIN")).json()
    assert out["signed_out"] >= 1 and not out["included_you"]
    assert client.get("/api/v1/admin/two-factor-design", headers=H(ADMIN, "ADMIN")).json()["status"].startswith("design only")


def test_health_and_restore_guide_are_read_only(client, auth_enforced):
    h = client.get("/api/v1/admin/health", headers=H("as-m2@alliedweldingsystems.com", "MANAGER")).json()
    keys = {i["key"] for i in h["items"]}
    assert {"backup", "monday_safe", "disk", "queue_drafts", "api_docs", "app_env"} <= keys
    assert all(i["tone"] in ("green", "amber", "red") for i in h["items"]) and all(i["fix"] for i in h["items"] if i["tone"] != "green")
    assert h["overall"] in ("green", "amber", "red")
    g = client.get("/api/v1/admin/restore-guide", headers=H("as-m2@alliedweldingsystems.com", "MANAGER")).json()
    assert g["restores_from_the_screen"] is False and len(g["steps"]) >= 6
    assert client.get("/api/v1/admin/health", headers=H("as-o@alliedweldingsystems.com", "OPERATOR")).status_code == 403


def test_admin_health_has_a_today_cache_item_green_when_on_amber_with_a_fix_when_off(monkeypatch):
    from app.config import settings
    from app.services import admin_health

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    item = next(i for i in admin_health.health()["items"] if i["key"] == "today_cache")
    assert item["tone"] == "green"
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    item = next(i for i in admin_health.health()["items"] if i["key"] == "today_cache")
    assert item["tone"] == "amber" and "TODAY_CACHE_SECONDS" in item["fix"] and "OFF" in item["text"]


def test_config_warns_when_the_today_cache_is_off_in_production():
    import pytest

    from app.config import Settings

    with pytest.warns(UserWarning, match="TODAY_CACHE_SECONDS is 0"):
        Settings(APP_ENV="production", TODAY_CACHE_SECONDS=0, _env_file=None)
