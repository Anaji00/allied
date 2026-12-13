"""Today is served from the last good answer and says when it was built; the first build that is still running says "partial", never "all clear". Temp DB; no outside calls."""
import threading
import time

from app.config import settings
from app.services import today_cache

USER = {"email": "tc@alliedweldingsystems.com", "role": "MANAGER"}
EMPTY = {"total": 0, "items": []}


def test_cache_off_builds_fresh_each_time_with_a_timestamp():
    calls = []
    out = today_cache.serve("t", USER, lambda: calls.append(1) or {"total": 1, "items": []}, EMPTY)
    again = today_cache.serve("t", USER, lambda: calls.append(1) or {"total": 1, "items": []}, EMPTY)
    assert len(calls) == 2 and out["partial"] is False and out["computed_at"]


def test_a_slow_first_build_is_partial_then_served_and_stale_answers_come_at_once(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 1)
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.05)
    today_cache.clear()
    gate = threading.Event()

    def slow():
        gate.wait(3)
        return {"total": 4, "items": [1, 2, 3, 4]}

    first = today_cache.serve("slow", USER, slow, EMPTY)
    assert first["partial"] is True and first["loading"] is True and first["computed_at"] is None and first["items"] == []      # not "all clear": still loading
    gate.set()
    for _ in range(50):
        got = today_cache.serve("slow", USER, slow, EMPTY)
        if not got["partial"]:
            break
        time.sleep(0.05)
    assert got["total"] == 4 and got["computed_at"]
    time.sleep(1.1)                                                                                  # now stale: the old answer comes back at once, a refresh runs behind it
    t0 = time.monotonic()
    old = today_cache.serve("slow", USER, lambda: (time.sleep(1.0), {"total": 5, "items": []})[1], EMPTY)
    assert time.monotonic() - t0 < 0.5 and old["total"] == 4 and old["stale"] is True
    today_cache.clear()


def test_the_routes_carry_computed_at(client, auth_enforced):
    from tests.conftest import staff_token

    h = {"Authorization": "Bearer " + staff_token("tc-route@alliedweldingsystems.com", "MANAGER")}
    d = client.get("/api/v1/my-day", headers=h).json()
    n = client.get("/api/v1/me/needs", headers=h).json()
    assert d["partial"] is False and d["computed_at"] and n["partial"] is False and n["computed_at"]
