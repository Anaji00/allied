"""The manager's Today, Chase and header counts stay quick as jobs and draft purchase orders pile up: no per-job work for the whole job list, one build of the day per request window. Temp DB and fakes only."""
import time

from app.config import settings
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401
from tests.test_adversary_round59b import _vendor
from tests.test_po_one_click import _draft_po


def test_e_the_manager_screens_stay_quick_with_a_realistic_pile_of_draft_pos(api, po_limit, monkeypatch):
    from app.services import time_saved, today_cache
    from app.services.coordination import jobs

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    for _ in range(12):
        _draft_po(api, vendor=_vendor("perf"))
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)                       # as in production: one build of the day is shared
    monkeypatch.setattr(settings, "TIME_SAVED_KEEP_SECONDS", 120.0)
    time_saved.reset_cache()
    today_cache.clear()
    calls = {"get": 0, "list": 0, "view": 0}
    real_get, real_list, real_view = jobs.get, jobs.list_jobs, jobs._view
    monkeypatch.setattr(jobs, "get", lambda *a, **k: (calls.__setitem__("get", calls["get"] + 1), real_get(*a, **k))[1])
    monkeypatch.setattr(jobs, "list_jobs", lambda *a, **k: (calls.__setitem__("list", calls["list"] + 1), real_list(*a, **k))[1])
    monkeypatch.setattr(jobs, "_view", lambda *a, **k: (calls.__setitem__("view", calls["view"] + 1), real_view(*a, **k))[1])
    slow = {}
    for p in ("/my-day?refresh=true", "/chase", "/me/counts", "/my-day", "/chase", "/me/counts"):
        t = time.time()
        r = api("get", p, role="MANAGER")
        took = time.time() - t
        assert r.status_code == 200, (p, r.text[:200])
        if took > 3.0:
            slow[p] = round(took, 1)
    assert not slow, slow
    assert calls["get"] <= 12 and calls["list"] <= 1, calls                       # no jobs.get per draft PO, no list_jobs(100) just to find approval steps
    seen = dict(calls)
    n_jobs = len(real_list("", "", "", 100, 0)["items"])
    assert seen["view"] <= n_jobs + 6, (seen, n_jobs)                            # the whole job list is worked out at most once (time saved), not once per screen


def test_two_simultaneous_cold_calls_make_one_build_and_other_people_are_not_held_up(monkeypatch):
    import threading

    from app.services import my_day, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    today_cache.clear()
    my_day._items_kept.clear()
    built = []

    def slow_items(user):
        built.append(user["email"])
        time.sleep(0.4)
        return {"need_action": 3, "items": [], "numbers": {}}

    monkeypatch.setattr(my_day, "items", slow_items)
    mgr = {"email": "single.flight@x.test", "role": "MANAGER"}
    out = []
    ts = [threading.Thread(target=lambda: out.append(my_day.items_cached(mgr))) for _ in range(2)]
    t0 = time.time()
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert built == [mgr["email"]] and out[0] == out[1] and time.time() - t0 < 0.9      # one build, both answers equal
    other = {"email": "someone.else@x.test", "role": "MANAGER"}
    my_day.items_cached(other)
    assert built.count(other["email"]) == 1                                              # per person, never shared across people
    today_cache.mark_dirty()
    my_day.items_cached(mgr)
    assert built.count(mgr["email"]) == 2                                                # a write drops the kept build


def test_many_simultaneous_calls_right_after_a_write_never_fail(monkeypatch):
    import threading

    from app.services import my_day, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    today_cache.clear()
    monkeypatch.setattr(my_day, "items", lambda user: (time.sleep(0.05), {"need_action": 1, "items": [], "numbers": {}})[1])
    u = {"email": "race.after.write@x.test", "role": "MANAGER"}
    today_cache.serve("my_day", u, lambda: my_day.items_cached(u), {"items": []})
    errors = []
    for _ in range(15):
        today_cache.mark_dirty()

        def go():
            try:
                today_cache.serve("my_day", u, lambda: my_day.items_cached(u), {"items": []})
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))
        ts = [threading.Thread(target=go) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    assert not errors, errors[:2]
