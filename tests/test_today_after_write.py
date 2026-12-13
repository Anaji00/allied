"""After a write Today keeps its last good answer (never an empty "Checking…"), gets the fresh answer when it builds fast enough, and stops saying scanning when the build ends."""
import threading
import time

import pytest

from app.config import settings
from app.services import today_cache

U = {"email": "aw@alliedweldingsystems.com", "role": "OPERATOR"}
EMPTY = {"total": 0, "items": []}


@pytest.fixture(autouse=True)
def cache_on(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 30)
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 2.0)
    today_cache.clear()
    yield
    today_cache.clear()


def _make(rows, delay=0.0):
    def fn():
        time.sleep(delay)
        return {"total": len(rows), "items": list(rows)}
    return fn


def test_a_slow_rebuild_after_a_write_serves_the_last_good_list_marked_stale_then_flips_to_not_scanning(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_AFTER_WRITE_SECONDS", 0.2)
    rows = [1, 2, 3]
    assert today_cache.serve("t", U, _make(rows), EMPTY)["total"] == 3
    today_cache.mark_dirty()
    rows.append(4)
    slow = today_cache.serve("t", U, _make(rows, 1.0), EMPTY)
    assert slow["total"] == 3 and slow["items"] and slow["stale"] is True and slow["scanning"] is True, "the old list stays, never an empty list with scanning"
    time.sleep(1.4)
    done = today_cache.serve("t", U, _make(rows, 1.0), EMPTY)
    assert done["total"] == 4 and done["scanning"] is False and done["as_of"] != slow["as_of"]


def test_a_fast_rebuild_after_a_write_returns_the_fresh_answer_at_once(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_AFTER_WRITE_SECONDS", 3.0)
    rows = [1]
    today_cache.serve("t", U, _make(rows), EMPTY)
    today_cache.mark_dirty()
    rows.append(2)
    out = today_cache.serve("t", U, _make(rows, 0.1), EMPTY)
    assert out["total"] == 2 and out["scanning"] is False


def test_a_build_that_started_before_the_write_cannot_overwrite_the_answer_after_it(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_AFTER_WRITE_SECONDS", 3.0)
    gate = threading.Event()
    old = {"total": 1, "items": [1]}
    today_cache.serve("t", U, _make(old["items"]), EMPTY)
    time.sleep(0.01)
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0.001)
    time.sleep(0.01)
    started = threading.Thread(target=lambda: today_cache.serve("t", U, lambda: (gate.wait(5), old)[1], EMPTY), daemon=True)
    started.start()
    time.sleep(0.2)
    today_cache.mark_dirty()
    gate.set()
    out = today_cache.serve("t", U, _make([1, 2]), EMPTY)
    assert out["total"] == 2


def test_the_first_scan_on_a_fresh_login_flips_to_not_scanning_when_it_ends(monkeypatch):
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.1)
    first = today_cache.serve("fresh", U, _make([1, 2], 0.8), EMPTY)
    assert first["scanning"] is True and first.get("as_of") is None            # still working: "Checking", never "All clear"
    time.sleep(1.2)
    second = today_cache.serve("fresh", U, _make([1, 2], 0.8), EMPTY)
    assert second["total"] == 2 and second["scanning"] is False and second["as_of"] and not second.get("stale")
