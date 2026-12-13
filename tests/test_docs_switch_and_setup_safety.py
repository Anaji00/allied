"""The API pages (/docs, /redoc, /openapi.json) follow APP_ENV, and the System page's "set these first" list asks for the production-safety settings."""
import pytest

from app.config import settings
from app.services import setup_check


def _items():
    return {i["key"]: i for i in setup_check.checklist()["items"]}


def test_the_api_pages_are_on_for_local_and_test_and_off_in_production_unless_forced(monkeypatch):
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", None)
    for env, expected in (("development", True), ("test", True), ("production", False), ("prod", False)):
        monkeypatch.setattr(settings, "APP_ENV", env)
        assert settings.api_docs_on is expected, env
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", True)
    assert settings.api_docs_on is True
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "API_DOCS_ENABLED", False)
    assert settings.api_docs_on is False


def test_the_test_app_still_serves_its_api_pages(client):
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


def test_the_app_object_takes_its_docs_urls_from_the_switch():
    import inspect
    import app.main as m

    src = inspect.getsource(m)
    assert 'docs_url="/docs" if settings.api_docs_on else None' in src and 'openapi_url="/openapi.json" if settings.api_docs_on else None' in src


def test_a_shipped_admin_password_is_not_ok_and_a_private_one_is(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "AlliedEnterprise2026!")
    it = _items()["admin_password"]
    assert it["ok"] is False and it["level"] == "needed" and "AlliedEnterprise2026!" not in str(it)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "short1!")
    assert _items()["admin_password"]["ok"] is False
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "a-long-private-passphrase-7391")
    assert _items()["admin_password"]["ok"] is True


def test_the_phone_link_key_must_be_set_on_its_own(monkeypatch):
    monkeypatch.setattr(settings, "QUICK_LINK_KEY", "")
    assert _items()["quick_link_key"]["ok"] is False and _items()["quick_link_key"]["level"] == "needed"
    monkeypatch.setattr(settings, "QUICK_LINK_KEY", "some-long-random-value-1234567890")
    assert _items()["quick_link_key"]["ok"] is True
    assert "some-long-random-value" not in str(setup_check.checklist())


def test_webhook_secrets_are_needed_only_when_monday_is_live(monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_WEBHOOK_SECRET", "")
    monkeypatch.setattr(settings, "MONDAY_WEBHOOK_TOKEN", "")
    monkeypatch.setattr(settings, "MONDAY_API_KEY", "k")
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", True)
    assert _items()["webhook_secret"]["ok"] is True                                  # simulating: no webhooks to protect
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", False)
    assert _items()["webhook_secret"]["ok"] is False and _items()["webhook_secret"]["level"] == "needed"
    monkeypatch.setattr(settings, "MONDAY_WEBHOOK_TOKEN", "long-random-token-abcdef")
    assert _items()["webhook_secret"]["ok"] is True


def test_a_public_funnel_outside_production_is_a_red_needed_item(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_FUNNEL", True)
    monkeypatch.setattr(settings, "APP_ENV", "development")
    it = _items()["public_not_test"]
    assert it["ok"] is False and it["level"] == "needed" and it["if_blank"].startswith("RED")
    assert "public_not_test" in setup_check.checklist()["needed_first"]
    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert _items()["public_not_test"]["ok"] is True
    monkeypatch.setattr(settings, "PUBLIC_FUNNEL", False)
    monkeypatch.setattr(settings, "APP_ENV", "development")
    assert _items()["public_not_test"]["ok"] is True


# ---- small walkthrough fixes: empty 200s instead of 404s, and a weekly sentence that says what it counts
def test_a_po_with_no_payment_schedule_and_an_item_with_no_thread_answer_an_empty_200(client, auth_enforced):
    from tests.conftest import staff_token

    mgr = {"Authorization": f"Bearer {staff_token('walk-m@alliedweldingsystems.com', 'MANAGER')}"}
    r = client.get("/api/v1/payments/po/987654", headers=mgr)
    assert r.status_code == 200 and r.json()["has_schedule"] is False and r.json()["tranches"] == [] and r.json()["po_id"] == 987654 and r.json()["message"]
    vw = {"Authorization": f"Bearer {staff_token('walk-v@alliedweldingsystems.com', 'VIEWER')}"}
    assert client.get("/api/v1/payments/po/987654", headers=vw).status_code == 403
    op = {"Authorization": f"Bearer {staff_token('walk-o@alliedweldingsystems.com', 'OPERATOR')}"}
    s = client.get("/api/v1/ai/thread-summary", params={"item_type": "job", "item_ref": "NOPE-1"}, headers=op)
    assert s.status_code == 200 and s.json()["messages"] == 0 and s.json()["engineer_needs"] == [] and s.json()["note"]


def test_the_weekly_sentence_says_these_are_sent_quotes_and_that_new_requests_are_elsewhere(client, auth_enforced):
    from tests.conftest import staff_token

    op = {"Authorization": f"Bearer {staff_token('walk-o2@alliedweldingsystems.com', 'OPERATOR')}"}
    out = client.get("/api/v1/ai/weekly-narrative", headers=op).json()
    assert "sent quote" in out["text"] and "waiting for an answer" in out["text"] and "new requests" in out["text"] and "Today" in out["text"]
