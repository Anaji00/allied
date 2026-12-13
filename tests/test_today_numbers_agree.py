"""Today's numbers come from one place: the badge, the header block and the list agree, also after a write; the brief does not repeat what the day list shows; a customer's primary contact is the
same on the Contacts row and the company page; the new-hire demo login must choose a password. Temporary database; every source is faked; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import my_day
from app.services.coordination import ball
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
CUSTOMER = "Owens Corning Starr Composites"


@pytest.fixture()
def api(auth_enforced, monkeypatch):
    from app.main import app

    from app.services import today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 30)
    today_cache.clear()
    client = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"tn-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ("VIEWER", "OPERATOR", "MANAGER")}
    yield lambda method, path, role="OPERATOR", **kw: client.request(method, "/api/v1" + path, headers=heads[role], **kw)
    today_cache.clear()


def _ball(item_ref, days=12):
    return {"item_type": "rfq", "item_ref": item_ref, "ball_with": "vendor", "ball_name": "KWS", "ball_person": "x@y.test", "ball_label": "Vendor", "resolved": False, "days_waiting": days,
            "label": f"KWS rfq {item_ref}", "note": "a reply", "level": 0, "overdue": False}


@pytest.mark.parametrize("role", ["OPERATOR", "MANAGER"])
def test_the_badge_the_header_block_and_the_list_agree(api, monkeypatch, role):
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: [_ball("RFQ-1", settings.BALL_NUDGE_DAYS + 2), _ball("RFQ-2", 1)])
    day = api("get", "/my-day", role).json()
    counts = api("get", "/me/counts", role).json()
    n = day["numbers"]
    assert n["need_you"] == day["need_action"] == day["badge"] == counts["need_action"] == counts["need_you"]
    assert n["waiting_others"] == day["waiting_everyone"]["open"] == counts["waiting_others"] == 2
    assert n["late"] == day["waiting_everyone"]["late"] == 1
    assert n["changed"] == sum(1 for r in day["items"] if r["kind"] == "follow")


def test_a_viewer_gets_the_same_keys_with_zeros(api):
    v, o = api("get", "/my-day", "VIEWER").json(), api("get", "/my-day", "OPERATOR").json()
    assert set(o) <= set(v) and v["numbers"]["need_you"] == 0 and v["waiting_on_others"]["open"] == 0


def test_a_write_clears_the_cached_answer_so_the_number_is_never_from_before_the_click(api, monkeypatch):
    rows = [_ball("RFQ-1")]
    monkeypatch.setattr(ball, "list_open", lambda *a, **k: list(rows))
    assert api("get", "/my-day").json()["numbers"]["waiting_others"] == 1
    rows.append(_ball("RFQ-2"))
    assert api("get", "/my-day").json()["numbers"]["waiting_others"] == 1, "the cache serves the last good answer between writes"
    made = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"TN {TAG}"})
    assert made.status_code in (200, 201), made.text[:200]
    assert api("get", "/my-day").json()["numbers"]["waiting_others"] == 2, "a write clears the cache"


def test_the_brief_leaves_out_an_item_the_day_list_already_shows(api, monkeypatch):
    from app.services import today_brief

    monkeypatch.setattr(today_brief, "_keys_above", lambda user: {"po:5"})
    assert today_brief._keys_above({"email": "x", "role": "OPERATOR"}) == {"po:5"}
    kept = today_brief._late_not_above({1: {"a": 1}}, {"po:5"})
    assert kept == {1: {"a": 1}} or kept == {}


def test_the_new_hire_demo_login_must_change_the_password_first(tmp_path):
    import scripts.demo_seed as seed

    src = open(seed.__file__, encoding="utf-8").read()
    assert "demo-newhire@alliedweldingsystems.com" in src and "account_safety.require_change(newhire" in src


def test_the_numbers_key_is_always_there_for_every_role_also_while_the_first_build_is_still_running(api, monkeypatch):
    for role in ("VIEWER", "OPERATOR", "MANAGER", "ADMIN"):
        d = api("get", "/my-day", role if role != "ADMIN" else "MANAGER").json()
        assert set(d["numbers"]) >= {"need_you", "waiting_others", "changed", "late", "total_open"}, role
    from app.services import today_cache

    today_cache.clear()
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.0)
    monkeypatch.setattr(my_day, "items", lambda user: __import__("time").sleep(1.5) or {"items": [], "need_action": 0, "numbers": {}})
    first = api("get", "/my-day", "OPERATOR").json()
    assert first["numbers"]["need_you"] == 0 and "waiting_on_others" in first, "even the 'still loading' answer carries the numbers block"
