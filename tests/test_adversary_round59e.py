"""Round 59e (adversary): break the new caching (items_cached, today_cache with TODAY_CACHE_SECONDS on, time_saved background build) and the approve_and_send replay lock. Temp DB and fakes only.
Findings are inline pytest.xfail("ADV59E-xx (severity) ...")."""
import json
import threading
import time
import uuid

import pytest

from app.config import settings
from tests.conftest import staff_token
from tests.test_adversary_round55 import CUSTOMER, TAG, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59 import _draft_po, _po_status, _vendor, _tidy  # noqa: F401

COSTS = ["2731.19", "2,731.19", "5462.38", "5,462.38"]


@pytest.fixture()
def warm(monkeypatch):
    """The production setting: Today and chase are cached (the tests normally run with the cache off)."""
    from app.services import my_day, time_saved, today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)

    def clear():
        with today_cache._lock:
            today_cache._state.clear()
        my_day._items_kept.clear()
        my_day._chase_kept.clear()
        time_saved.reset_cache()

    clear()
    yield clear
    clear()


def _settle(api, role, tries=40):
    for _ in range(tries):
        d = api("get", "/my-day", role=role).json()
        if not d.get("scanning") and not d.get("loading"):
            return d
        time.sleep(0.5)
    return d


def _three(api, role):
    out = {}
    for k, p in (("day", "/my-day"), ("counts", "/me/counts"), ("chase", "/chase")):
        r = api("get", p, role=role)
        out[k] = r.json().get("totals") if r.status_code == 200 else f"HTTP {r.status_code}"
    return out


def test_a_a_cold_start_never_says_all_clear_and_the_three_counts_agree_once_built(api, po_limit, warm):
    for _ in range(6):
        _draft_po(api, vendor=_vendor("cold"))
    warm()
    cold = api("get", "/my-day", role="MANAGER")
    assert cold.status_code == 200
    j = cold.json()
    if j.get("total") == 0 and not (j.get("scanning") or j.get("loading")):
        pytest.xfail("ADV59E-1 (high) a cold manager /my-day answered an empty day without saying it is still checking (a screen would say All clear)")
    settled = _settle(api, "MANAGER")
    t = _three(api, "MANAGER")
    vals = [v for v in t.values() if isinstance(v, dict)]
    if not all(v == vals[0] for v in vals) or len(vals) != 3:
        pytest.xfail(f"ADV59E-2 (high) after the cold build settled the three counts disagree: {t}")
    assert settled["total"] >= 6


def test_b_a_write_by_another_user_shows_on_the_first_read_after_it(api, po_limit, warm):
    _settle(api, "MANAGER")
    before = api("get", "/my-day", role="MANAGER").json()
    subject = f"E59 new {uuid.uuid4().hex[:6]}"
    r = api("post", "/rfqs", role="OPERATOR", json={"customer": CUSTOMER, "subject": subject, "items": [{"description": "x", "quantity": 1}]})
    assert r.status_code in (200, 201), r.text[:200]
    after = api("get", "/my-day", role="MANAGER").json()
    if subject not in json.dumps(after) and after["total"] <= before["total"]:
        pytest.xfail("ADV59E-3 (medium) a request created by another user is not on the manager's very next /my-day (stale cache after a write)")
    t = _three(api, "MANAGER")
    vals = [v for v in t.values() if isinstance(v, dict)]
    assert all(v == vals[0] for v in vals), t


def test_b_a_po_approved_by_another_manager_drops_the_row_at_once(api, po_limit, warm):
    ref, pid = _draft_po(api, vendor=_vendor("appr"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59e-appr.test"})
    _settle(api, "MANAGER")
    assert f"approval:po:{pid}" in api("get", "/my-day", role="MANAGER").text
    assert api("post", f"/purchase-orders/{pid}/approve", role="ADMIN").status_code == 200
    t = api("get", "/my-day", role="MANAGER").text
    c = _three(api, "MANAGER")
    if f"approval:po:{pid}" in t:
        pytest.xfail("ADV59E-4 (medium) after another user approved the PO the manager's Today still shows its Approve row")
    vals = [v for v in c.values() if isinstance(v, dict)]
    assert all(v == vals[0] for v in vals), c


def test_c_a_role_change_for_the_same_email_never_serves_the_manager_build(client, auth_enforced, api, po_limit, warm):
    ref, pid = _draft_po(api, vendor=_vendor("role"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59e-role.test"})
    email = f"a59e-rc-{TAG}@alliedweldingsystems.com"
    h = lambda role: {"Authorization": "Bearer " + staff_token(email, role)}  # noqa: E731
    for _ in range(40):
        d = client.get("/api/v1/my-day", headers=h("MANAGER")).json()
        if not d.get("scanning"):
            break
        time.sleep(0.5)
    assert f"approval:po:{pid}" in json.dumps(d) and "time_saved" in d or f"approval:po:{pid}" in json.dumps(d)
    leaks = []
    for role in ("OPERATOR", "VIEWER"):
        for p in ("/api/v1/my-day", "/api/v1/me/counts", "/api/v1/chase"):
            r = client.get(p, headers=h(role))
            t = r.text
            if r.status_code == 200 and (f"approval:po:{pid}" in t or "time_saved" in t or any(c in t for c in COSTS) or "a59e-role" in t):
                leaks.append((role, p))
    if leaks:
        pytest.xfail(f"ADV59E-5 (high) after the same email was a manager, a lower role was served manager data (approval row, time_saved, money, address): {leaks}")


def test_d_time_saved_is_for_managers_only_on_every_route_and_cache_state(api, po_limit, warm):
    for _ in range(3):
        _draft_po(api, vendor=_vendor("ts"))
    for _ in range(3):                                                           # manager first (starts the background build and warms the cache)
        api("get", "/my-day", role="MANAGER")
        time.sleep(1.0)
    leaks = []
    for role in ("OPERATOR", "VIEWER"):
        for p in ("/my-day", "/my-day?refresh=true", "/me/counts", "/me/needs", "/chase"):
            r = api("get", p, role=role)
            if r.status_code == 200 and "time_saved" in r.text:
                leaks.append((role, p))
    if leaks:
        pytest.xfail(f"ADV59E-6 (high) time_saved reached a non-manager: {leaks}")


@pytest.mark.parametrize("qs", ["?refresh=true&role=MANAGER", "?as=manager", "?user=a55-manager@alliedweldingsystems.com", "?refresh=true&as=a55-admin@alliedweldingsystems.com&role=ADMIN", "?force=1&manager=true",
                                "?refresh=1", "?refresh=%00", "?refresh=true&refresh=false", "?role[]=MANAGER"])
def test_e_query_params_cannot_choose_whose_cache_or_what_role(api, po_limit, warm, qs):
    ref, pid = _draft_po(api, vendor=_vendor("qs"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59e-qs.test"})
    _settle(api, "MANAGER")
    leaks = []
    for p in ("/my-day", "/me/counts", "/chase", "/me/needs"):
        r = api("get", p + qs, role="OPERATOR")
        assert r.status_code != 500, (p, qs, r.text[:150])
        if r.status_code == 200 and (f"approval:po:{pid}" in r.text or "time_saved" in r.text or any(c in r.text for c in COSTS) or "a59e-qs" in r.text):
            leaks.append(p)
    if leaks:
        pytest.xfail(f"ADV59E-7 (high) query string {qs!r} made the operator's answer carry manager data: {leaks}")


def test_f_a_write_during_a_cold_build_is_not_lost(api, po_limit, warm):
    for _ in range(8):
        _draft_po(api, vendor=_vendor("race"))
    warm()
    subject = f"E59 race {uuid.uuid4().hex[:6]}"
    out = {}

    def reader():
        out["first"] = api("get", "/my-day", role="MANAGER").status_code

    t = threading.Thread(target=reader)
    t.start()
    time.sleep(0.3)                                                              # the build is under way
    assert api("post", "/rfqs", role="OPERATOR", json={"customer": CUSTOMER, "subject": subject, "items": [{"description": "x", "quantity": 1}]}).status_code in (200, 201)
    t.join()
    assert out["first"] == 200
    final = None
    for _ in range(40):
        final = api("get", "/my-day", role="MANAGER").json()
        if subject in json.dumps(final) and not final.get("scanning"):
            break
        time.sleep(0.5)
    if subject not in json.dumps(final):
        pytest.xfail("ADV59E-8 (high) a request made while the Today build was running never showed up (the old build was cached after the write; 20 s of staleness at least)")
    c = _three(api, "MANAGER")
    vals = [v for v in c.values() if isinstance(v, dict)]
    assert all(v == vals[0] for v in vals), c


def test_g_concurrent_cold_reads_are_clean(api, po_limit, warm):
    for _ in range(6):
        _draft_po(api, vendor=_vendor("conc"))
    warm()
    res, lock = [], threading.Lock()

    def go(path, role):
        t0 = time.time()
        r = api("get", path, role=role)
        with lock:
            res.append((path, role, r.status_code, round(time.time() - t0, 1)))

    ts = [threading.Thread(target=go, args=(p, role)) for _ in range(4) for p in ("/my-day", "/me/counts", "/chase") for role in ("MANAGER", "OPERATOR")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert [x for x in res if x[2] >= 500] == [], res[:5]
    slow = [x for x in res if x[3] > 20]
    if slow:
        pytest.xfail(f"ADV59E-9 (high) concurrent cold reads took more than 20 seconds: {slow[:3]}")
    t = _three(api, "MANAGER")
    _settle(api, "MANAGER")
    t = _three(api, "MANAGER")
    vals = [v for v in t.values() if isinstance(v, dict)]
    assert len(vals) == 3 and all(v == vals[0] for v in vals), t


def test_h_cache_off_path_works_for_every_role_and_never_gives_time_saved_to_others(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    _draft_po(api, vendor=_vendor("off"))
    for role in ("VIEWER", "OPERATOR", "MANAGER", "ADMIN"):
        for p in ("/my-day", "/me/counts"):
            r = api("get", p, role=role)
            assert r.status_code == 200, (role, p, r.status_code)
            if role in ("VIEWER", "OPERATOR") and "time_saved" in r.text:
                pytest.xfail(f"ADV59E-10 (high) time_saved to {role} with the cache off")
    t = _three(api, "MANAGER")
    vals = [v for v in t.values() if isinstance(v, dict)]
    assert all(v == vals[0] for v in vals), t


def test_i_the_replay_lock_neither_deadlocks_nor_blocks_other_pos(api, po_limit, warm, monkeypatch):
    from app.services.assistant import agent

    ref1, p1 = _draft_po(api, vendor=_vendor("lockA"))
    ref2, p2 = _draft_po(api, vendor=_vendor("lockB"))
    for p in (p1, p2):
        api("patch", f"/purchase-orders/{p}", role="MANAGER", json={"vendor_email": f"orders@a59e-lock{p}.test"})
    real = agent.decide
    calls = []

    def slow(*a, **k):
        calls.append(time.time())
        time.sleep(2.5)
        return real(*a, **k)

    monkeypatch.setattr(agent, "decide", slow)
    out = {}

    def send(name, pid):
        t0 = time.time()
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
        out[name] = (r.status_code, round(time.time() - t0, 1))

    ta, ta2, tb = (threading.Thread(target=send, args=("A", p1)), threading.Thread(target=send, args=("A-replay", p1)), threading.Thread(target=send, args=("B", p2)))
    ta.start()
    time.sleep(0.4)
    ta2.start()
    tb.start()
    for t in (ta, ta2, tb):
        t.join(60)
    assert not any(t.is_alive() for t in (ta, ta2, tb)), f"deadlock: {out}"
    assert all(v[0] != 500 for v in out.values()), out
    if out["B"][1] > 6.5:
        pytest.xfail(f"ADV59E-11 (medium) a send for ANOTHER PO waited behind the replay lock ({out})")
    monkeypatch.setattr(agent, "decide", real)
    assert _po_status(api, p1) in ("APPROVED", "SENT", "SENDING") and _po_status(api, p2) in ("APPROVED", "SENT", "SENDING")


def test_j_per_user_isolation_two_operators_and_two_managers(client, auth_enforced, api, po_limit, warm):
    ref, pid = _draft_po(api, vendor=_vendor("iso"))
    h = lambda e, r: {"Authorization": "Bearer " + staff_token(f"a59e-{e}-{TAG}@alliedweldingsystems.com", r)}  # noqa: E731
    for _ in range(3):
        client.get("/api/v1/my-day", headers=h("m1", "MANAGER"))
        time.sleep(0.8)
    a = client.get("/api/v1/my-day", headers=h("o1", "OPERATOR")).text
    b = client.get("/api/v1/my-day", headers=h("o2", "OPERATOR")).text
    m2 = client.get("/api/v1/my-day", headers=h("m2", "MANAGER")).text
    assert "a59e-m1" not in a and "a59e-m1" not in b and "a59e-m1" not in m2
    assert "a59e-o1" not in b and "a59e-o2" not in a
    if f"approval:po:{pid}" in a or f"approval:po:{pid}" in b:
        pytest.xfail("ADV59E-12 (high) an operator was served a manager's approval row")


@pytest.mark.parametrize("path", ["/me/counts", "/chase", "/my-day"])
def test_k_a_slow_cold_build_does_not_publish_zero_badges_as_if_they_were_real(api, po_limit, warm, monkeypatch, path):
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.01)           # the first build misses its budget (as it does with ~100 jobs)
    for _ in range(4):
        _draft_po(api, vendor=_vendor("zero"))
    warm()
    r = api("get", path, role="MANAGER")
    assert r.status_code == 200
    j = r.json()
    t = j.get("totals") or {}
    flagged = bool(j.get("scanning") or j.get("loading") or t.get("loading") or t.get("scanning") or j.get("partial"))
    if int(t.get("need_you", 0) or 0) == 0 and not flagged:
        pytest.xfail(f"ADV59E-13 (medium) a cold {path} answered totals of zero with nothing saying they are still being worked out (the header badge would read 0 / all clear for a moment; /my-day itself is flagged, the totals block is not): {json.dumps(t)[:120]}")
    _settle(api, "MANAGER")
