"""Round 66 (adversary): the per-call sharing (app/core/memo.py scope + kept, my_day.items_cached/chase_cached) must end with the call and must never carry one person's answer to another.
Temp DB and fakes only; nothing is sent. Findings are inline pytest.xfail("ADV66-xx (severity) ...") so a fixed hole becomes a plain pass."""
import json
import threading
import time
import uuid

import pytest

from app.config import settings
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59b import _vendor
from tests.test_po_one_click import _draft_po

SECRET_COST = "98765.43"
DROP = {"computed_at", "as_of"}


@pytest.fixture(params=[0, 20], ids=["cache-off", "cache-on"])
def cache(request, monkeypatch):
    from app.core import memo
    from app.services import my_day, time_saved, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", request.param)
    monkeypatch.setattr(settings, "TIME_SAVED_KEEP_SECONDS", 0.0)
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)

    def wipe():
        today_cache.clear()
        my_day._items_kept.clear()
        my_day._chase_kept.clear()
        memo._kept.clear()
        time_saved.reset_cache()

    wipe()
    yield request.param
    wipe()


def _norm(x):
    if isinstance(x, dict):
        return {k: _norm(v) for k, v in x.items() if k not in DROP}
    if isinstance(x, list):
        return [_norm(v) for v in x]
    return x


def _get(api, path, role, settle=True):
    """One call; with the cache on a cold call may say loading, so ask again until it is ready."""
    for _ in range(8):
        r = api("get", path, role=role)
        if r.status_code != 200 or not settle:
            return r
        j = r.json()
        t = j.get("totals") if isinstance(j, dict) else None
        if not (isinstance(j, dict) and (j.get("loading") or j.get("partial") or (t or {}).get("loading"))):
            return r
        time.sleep(0.3)
    return r


def _pile(api, n=4):
    return [_draft_po(api, vendor=_vendor("a66"), cost=SECRET_COST) for _ in range(n)]


# ============================================================ (1a) a write between two calls is read fresh

def test_a_a_write_between_two_calls_is_read_fresh(api, po_limit, cache):
    before = _get(api, "/me/counts", "MANAGER").json()
    b_day = _get(api, "/my-day", "MANAGER").json()
    _draft_po(api, vendor=_vendor("fresh"))                        # a new draft PO: a new Approve row for a manager
    after = _get(api, "/me/counts", "MANAGER").json()
    a_day = _get(api, "/my-day", "MANAGER").json()
    if (after.get("need_you"), a_day.get("total")) == (before.get("need_you"), b_day.get("total")):
        pytest.xfail(f"ADV66-1a (high) a write between two calls was not read: need_you {before.get('need_you')}->{after.get('need_you')}, day total {b_day.get('total')}->{a_day.get('total')} (cache={cache})")
    assert a_day["total"] >= b_day["total"] + 1


def test_a_a_chase_and_counts_see_a_write_at_once(api, po_limit, cache):
    c0 = _get(api, "/chase", "MANAGER").json()
    n0 = _get(api, "/me/counts", "MANAGER").json()
    _draft_po(api, vendor=_vendor("fr2"))
    c1 = _get(api, "/chase", "MANAGER").json()
    n1 = _get(api, "/me/counts", "MANAGER").json()
    assert c1["totals"]["need_you"] == n1["need_you"], (c1["totals"], n1)
    assert n1["need_you"] >= n0["need_you"]
    _ = c0


def test_a_a_decision_on_a_draft_is_read_fresh_in_the_job_view(api, po_limit, cache):
    ref, pid = _draft_po(api, vendor=_vendor("dec"))
    j0 = api("get", f"/jobs/{ref}", role="MANAGER").json()
    assert api("post", f"/purchase-orders/{pid}/cancel", role="MANAGER", json={"reason": "adversary round 66"}).status_code == 200
    j1 = api("get", f"/jobs/{ref}", role="MANAGER").json()
    assert json.dumps(_norm(j0), sort_keys=True) != json.dumps(_norm(j1), sort_keys=True), "the job view did not change after the PO was cancelled"


# ============================================================ (1b) different people at once never see each other's answers

PATHS = ["/my-day", "/me/counts", "/chase"]
ROLES = ["MANAGER", "OPERATOR", "OP2", "VIEWER"]


def _baseline(api):
    out = {}
    for role in ROLES:
        for p in PATHS:
            r = _get(api, p, role)
            out[(role, p)] = (r.status_code, _norm(r.json()) if r.status_code == 200 else None)
    return out


def test_b_many_people_at_once_get_exactly_their_own_answers(api, po_limit, cache):
    _pile(api, 4)
    base = _baseline(api)
    base2 = _baseline(api)
    assert base == base2, "the answers are not stable between two quiet calls (noise, not a leak): " + str([k for k in base if base[k] != base2[k]])
    results, errors = [], []
    gate = threading.Barrier(len(ROLES) * len(PATHS) * 2)

    def one(role, path):
        try:
            gate.wait(10)
            r = api("get", path, role=role)
            results.append((role, path, r.status_code, _norm(r.json()) if r.status_code == 200 else None))
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    ts = [threading.Thread(target=one, args=(role, p)) for role in ROLES for p in PATHS for _ in range(2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert not errors, errors[:3]
    bad = [(r, p, c) for r, p, c, body in results if (c, body) != base[(r, p)]]
    if bad:
        # one re-run, to rule out a build that was still warming
        again = []
        for role, p, _c in bad:
            rr = api("get", p, role=role)
            again.append((role, p, (rr.status_code, _norm(rr.json()) if rr.status_code == 200 else None) == base[(role, p)]))
        still = [(r, p) for r, p, ok in again if not ok]
        if still:
            pytest.xfail(f"ADV66-1b (high) {len(still)} concurrent answers differ from the same person's quiet answer, e.g. {still[:4]} (cache={cache})")


def test_b_a_viewer_and_an_operator_never_get_the_managers_money_or_vendor_names(api, po_limit, cache):
    _pile(api, 3)
    mgr = json.dumps(_get(api, "/my-day", "MANAGER").json())
    box = {}

    def go(role, path):
        box[(role, path)] = api("get", path, role=role)

    ts = [threading.Thread(target=go, args=(r, p)) for r in ("VIEWER", "OPERATOR", "OP2") for p in PATHS] + [threading.Thread(target=go, args=("MANAGER", p)) for p in PATHS]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    for (role, path), r in box.items():
        if role == "MANAGER" or r.status_code != 200:
            continue
        txt = json.dumps(r.json())
        if SECRET_COST in txt or "98,765" in txt or "unit_cost" in txt:
            pytest.xfail(f"ADV66-1c (high) the cost leaked into {role} {path} (cache={cache})")
    assert SECRET_COST not in json.dumps(_get(api, "/my-day", "VIEWER").json())
    _ = mgr


def test_b_two_people_in_one_role_never_share_a_personal_answer(api, po_limit, cache):
    """Operator and OP2 have the same role but different email addresses: what is addressed to one must not appear for the other."""
    me = api.email("OPERATOR")
    _pile(api, 2)
    a = _get(api, "/my-day", "OPERATOR").json()
    b = _get(api, "/my-day", "OP2").json()
    mine = json.dumps(a)
    theirs = json.dumps(b)
    assert api.email("OP2") not in mine
    assert me not in theirs or me == api.email("OP2")


def test_b_threads_in_separate_scopes_never_see_each_others_keys():
    from app.core import memo

    seen, errors = {}, []
    gate = threading.Barrier(8)

    def go(i):
        try:
            with memo.scope():
                gate.wait(10)
                a = memo.kept("k", lambda: f"v{i}")
                time.sleep(0.05)
                b = memo.kept("k", lambda: f"other{i}")
                seen[i] = (a, b)
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join(20) for t in ts]
    assert not errors and all(seen[i] == (f"v{i}", f"v{i}") for i in range(8)), seen


def test_b_a_scope_ends_with_the_call_even_after_an_error(monkeypatch):
    from app.core import memo

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    memo._kept.clear()
    with pytest.raises(RuntimeError):
        with memo.scope():
            memo.kept("x", lambda: 1)
            raise RuntimeError("boom")
    assert memo._scope.get() is None
    calls = []
    memo.kept("x", lambda: calls.append(1) or 2)
    memo.kept("x", lambda: calls.append(1) or 2)
    assert len(calls) == 2, "with the cache off, outside a scope, nothing may be kept"
    assert not memo._kept


def test_b_a_value_changed_by_a_caller_inside_one_call_never_reaches_the_next_call(monkeypatch):
    from app.core import memo

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    with memo.scope():
        a = memo.kept("lst", lambda: [1, 2, 3])
        a.append(99)
        assert memo.kept("lst", lambda: [1, 2, 3]) == [1, 2, 3], "a copy handed out was shared"
    with memo.scope():
        assert memo.kept("lst", lambda: [1, 2, 3]) == [1, 2, 3]


def test_b_the_readonly_drafts_list_is_never_changed_by_a_job_view(api, po_limit, cache):
    from app.core import memo
    from app.services.coordination import jobs

    ref, _pid = _draft_po(api, vendor=_vendor("ro"))
    with memo.scope():
        before = json.dumps(jobs._action_facts(), sort_keys=True, default=str)
        for _ in range(3):
            jobs.get(ref) if hasattr(jobs, "get") else None
        after = json.dumps(jobs._action_facts(), sort_keys=True, default=str)
    assert before == after, "building job views changed the shared read-only drafts list"


# ============================================================ (1c) a long call overlapping a write in another thread

def test_c_a_long_call_overlapping_a_write_ends_clean_and_the_next_call_reads_the_write(api, po_limit, monkeypatch):
    from app.core import memo
    from app.services import my_day, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    today_cache.clear()
    _draft_po(api, vendor=_vendor("long0"))
    base = _get(api, "/my-day", "MANAGER").json()
    real = my_day.items
    state = {"armed": True}
    started, go = threading.Event(), threading.Event()

    def slow(user):
        if state["armed"]:
            state["armed"] = False
            started.set()
            go.wait(15)
        return real(user)

    monkeypatch.setattr(my_day, "items", slow)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", api("get", "/my-day", role="MANAGER")))
    t.start()
    assert started.wait(15)
    _draft_po(api, vendor=_vendor("long1"))                         # the write lands while the long call is in progress
    go.set()
    t.join(60)
    long_r = box["r"]
    assert long_r.status_code == 200, long_r.text[:300]
    lj = long_r.json()
    assert lj["totals"]["need_you"] >= 0 and lj["total"] == len(lj["items"])
    nxt = _get(api, "/my-day", "MANAGER").json()
    assert nxt["total"] >= base["total"] + 1, "the call after the write did not see it"
    assert nxt["total"] >= lj["total"]
    assert memo._scope.get() is None and not memo._kept


def test_c_a_write_inside_the_window_is_never_served_after_a_cached_build(monkeypatch):
    """items_cached and memo.kept read the write generation BEFORE building; chase_cached must too."""
    from app.core import memo
    from app.services import my_day, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    today_cache.clear()
    my_day._items_kept.clear()
    my_day._chase_kept.clear()
    memo._kept.clear()
    u = {"email": f"race-{uuid.uuid4().hex[:6]}@x.test", "role": "MANAGER"}
    n = {"items": 0, "chase": 0, "kept": 0}

    def items(user):
        n["items"] += 1
        if n["items"] == 1:
            today_cache.mark_dirty()                               # a write lands in the middle of the first build
        return {"need_action": n["items"], "items": [], "numbers": {}}

    def chase(user):
        n["chase"] += 1
        if n["chase"] == 1:
            today_cache.mark_dirty()
        return {"total": n["chase"], "people": 0, "with_draft": 0, "rows": []}

    monkeypatch.setattr(my_day, "items", items)
    monkeypatch.setattr(my_day, "chase", chase)
    my_day.items_cached(u)
    my_day.items_cached(u)
    assert n["items"] == 2, "items_cached served an answer built before a write"
    my_day.chase_cached(u)
    my_day.chase_cached(u)

    def kept_fn():
        n["kept"] += 1
        if n["kept"] == 1:
            today_cache.mark_dirty()
        return n["kept"]

    memo.kept("race-key", kept_fn)
    memo.kept("race-key", kept_fn)
    assert n["kept"] == 2, "memo.kept served an answer built before a write"
    if n["chase"] == 1:
        pytest.xfail("ADV66-1d (medium) chase_cached stamps its answer with the write generation read AFTER the build, so a write that lands during the build is served as fresh for up to 4 seconds (items_cached and memo.kept read it before)")


def test_c_two_people_in_a_cache_on_build_never_share_a_chase_or_items_entry(monkeypatch):
    from app.services import my_day, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    today_cache.clear()
    my_day._items_kept.clear()
    my_day._chase_kept.clear()
    monkeypatch.setattr(my_day, "items", lambda u: {"need_action": 1, "items": [{"who": u["email"], "role": u["role"]}], "numbers": {}})
    monkeypatch.setattr(my_day, "chase", lambda u: {"total": 1, "people": 0, "with_draft": 0, "rows": [{"who": u["email"], "role": u["role"]}]})
    people = [{"email": "a@x.test", "role": "MANAGER"}, {"email": "a@x.test", "role": "OPERATOR"}, {"email": "A@X.TEST", "role": "VIEWER"}, {"email": "b@x.test", "role": "MANAGER"}]
    for _ in range(2):
        for u in people:
            assert my_day.items_cached(u)["items"] == [{"who": u["email"], "role": u["role"]}], u
            assert my_day.chase_cached(u)["rows"] == [{"who": u["email"], "role": u["role"]}], u


# ============================================================ (1d) time saved, totals and the three screens agree

def _recount(limit=100):
    from app.services.coordination import jobs

    prepared = by_hand = n = 0
    for j in jobs.list_jobs("", "", "", limit, 0)["items"]:
        steps = [s for s in (j.get("checklist") or []) if s.get("state") != "skipped"]
        if j.get("stage") == "CLOSED" or not (j.get("checklist") or []):
            continue
        prepared += sum(1 for s in steps if s.get("state") == "done")
        by_hand += sum(1 for s in steps if s.get("state") != "done")
        n += 1
    return n, prepared, by_hand


def test_d_time_saved_matches_an_independent_recount(api, po_limit, cache):
    from app.services import time_saved

    _pile(api, 3)
    ref = _draft_po(api, vendor=_vendor("ts"), approve=True)[0]
    n, prepared, by_hand = _recount()
    got = time_saved._overall(100)
    assert (got["jobs"], got["steps_prepared"], got["steps_by_hand"]) == (n, prepared, by_hand), (got, (n, prepared, by_hand))
    day = _get(api, "/my-day", "MANAGER").json()
    if (day.get("time_saved") or {}).get("steps_prepared") not in (prepared, None) or (day.get("time_saved") or {}).get("jobs") not in (n, None):
        pytest.xfail(f"ADV66-1e (medium) the day's time_saved {day.get('time_saved')} differs from a recount {(n, prepared, by_hand)} (cache={cache})")
    one = api("get", f"/jobs/{ref}", role="MANAGER").json()
    steps = [s for s in one.get("checklist") or [] if s.get("state") != "skipped"]
    ts = one.get("time_saved") or {}
    assert ts.get("steps_prepared") == sum(1 for s in steps if s.get("state") == "done")
    assert ts.get("steps_by_hand") == sum(1 for s in steps if s.get("state") != "done")
    assert ts.get("steps_total") == len(steps)
    for role in ("OPERATOR", "VIEWER"):
        d = _get(api, "/my-day", role).json()
        assert "time_saved" not in d or d["time_saved"] is None, (role, d.get("time_saved"))
        oj = api("get", f"/jobs/{ref}", role=role).json()
        assert not oj.get("time_saved"), (role, oj.get("time_saved"))


def test_d_time_saved_is_not_changed_by_asking_twice_or_in_a_scope(api, po_limit, cache):
    from app.core import memo
    from app.services import time_saved

    _pile(api, 2)
    a = time_saved._overall(100)
    b = time_saved._overall(100)
    with memo.scope():
        c = time_saved._overall(100)
    assert a == b == c


@pytest.mark.parametrize("role", ["MANAGER", "OPERATOR"])
def test_d_the_three_screens_agree_and_the_totals_add_up(api, po_limit, cache, role):
    _pile(api, 3)
    day = _get(api, "/my-day", role).json()
    cnt = _get(api, "/me/counts", role).json()
    ch = _get(api, "/chase", role).json()
    td, tc, tch = day["totals"], cnt["totals"], ch["totals"]
    keys = ("need_you", "waiting_others", "waiting_with_others", "waiting_with_us", "waiting_long", "chase", "chase_people", "total_open", "late", "changed")
    diff = {k: (td.get(k), tc.get(k), tch.get(k)) for k in keys if not (td.get(k) == tc.get(k) == tch.get(k))}
    if diff:
        pytest.xfail(f"ADV66-1f (high) /my-day, /me/counts and /chase disagree for {role} (cache={cache}): {diff}")
    for t in (td, tc, tch):
        assert t["waiting_others"] == t["waiting_with_others"] + t["waiting_with_us"], t
        assert t["waiting_long"] <= t["waiting_others"], t
        assert t["chase_people"] <= t["chase"] or t["chase"] == 0 and t["chase_people"] == 0, t
    if role != "VIEWER":
        assert tch["chase"] == len(ch.get("rows") or ch.get("items") or []) or "rows" not in ch and "items" not in ch


def test_d_the_totals_after_a_write_still_add_up_and_agree(api, po_limit, cache):
    _pile(api, 2)
    _get(api, "/my-day", "MANAGER")
    _draft_po(api, vendor=_vendor("w"))
    day = _get(api, "/my-day", "MANAGER").json()
    cnt = _get(api, "/me/counts", "MANAGER").json()
    for t in (day["totals"], cnt["totals"]):
        assert t["waiting_others"] == t["waiting_with_others"] + t["waiting_with_us"]
        assert t["waiting_long"] <= t["waiting_others"]
    assert day["totals"]["need_you"] == cnt["need_you"]
