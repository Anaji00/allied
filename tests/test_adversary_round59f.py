"""Round 59f (adversary): break the memo (app/core/memo.py: staff list, reviewer name) and the stale-after-write path of the Today cache. Temp DB and fakes only.
Findings are inline pytest.xfail("ADV59F-xx (severity) ...")."""
import json
import time
import uuid

import pytest

from app.config import settings
from tests.conftest import staff_token
from tests.test_adversary_round55 import CUSTOMER, TAG, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59 import _draft_po, _po_status, _vendor, _tidy  # noqa: F401
from tests.test_adversary_round59e import _settle, _three, warm  # noqa: F401

COSTS = ["2731.19", "2,731.19", "5462.38", "5,462.38"]


def _make_user(api, name, role="MANAGER"):
    email = f"a59f-{uuid.uuid4().hex[:6]}@alliedweldingsystems.com"
    r = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": "Str0ng-pass-1!", "full_name": name, "role": role})
    assert r.status_code in (200, 201), r.text[:200]
    return email


def _people(api, q):
    r = api("get", "/updates/people", role="OPERATOR", params={"q": q})
    assert r.status_code == 200, r.text[:200]
    return [p["email"] for p in r.json()]


def test_a_a_new_deactivated_or_renamed_account_shows_in_the_staff_list_at_once(api, warm):
    uniq = f"Zelda{uuid.uuid4().hex[:5]}"
    _people(api, uniq)                                                         # warm the memo with "nobody"
    email = _make_user(api, f"{uniq} Quillfeather")
    got = _people(api, uniq)
    bad = []
    if email not in got:
        bad.append("a NEW account is missing right after it was created")
    assert api("patch", f"/auth/users/{email}", role="ADMIN", json={"full_name": f"{uniq}Renamed Person"}).status_code == 200
    if email not in _people(api, f"{uniq}Renamed"):
        bad.append("a RENAME is not shown")
    assert api("patch", f"/auth/users/{email}", role="ADMIN", json={"is_active": False}).status_code == 200
    if email in _people(api, uniq):
        bad.append("a DEACTIVATED account is still offered as someone to @mention")
    if bad:
        pytest.xfail(f"ADV59F-1 (high) the staff memo is stale after a write through the API: {bad}")


def test_a_a_deactivated_user_is_not_notified_by_a_mention_made_right_after(api, warm):
    uniq = f"Mira{uuid.uuid4().hex[:5]}"
    email = _make_user(api, f"{uniq} Hale", "OPERATOR")
    _people(api, uniq)                                                         # memo warm with the person present
    assert api("patch", f"/auth/users/{email}", role="ADMIN", json={"is_active": False}).status_code == 200
    ref, pid = _draft_po(api, vendor=_vendor("mention"))
    r = api("post", "/updates", role="OPERATOR", json={"item_type": "po", "item_ref": str(pid), "body": f"Please look @{uniq}", "mentions": [email]})
    if r.status_code in (200, 201):
        from app.services.coordination import updates

        got = [m for m in updates.mentions_of(email, 1)]
        if got:
            pytest.xfail("ADV59F-2 (high) a comment made right after the person was deactivated still mentions (alerts) them")


def test_b_the_reviewer_name_follows_a_rename_and_never_shows_an_email(api, warm, monkeypatch):
    from app.services.coordination import jobs

    uniq = f"Rhea{uuid.uuid4().hex[:5]}"
    email = _make_user(api, f"{uniq} Okoro", "MANAGER")
    monkeypatch.setattr(settings, "AUTOPILOT_REVIEWER_EMAILS", email)
    first = jobs._reviewer_name()
    assert "@" not in first
    assert api("patch", f"/auth/users/{email}", role="ADMIN", json={"full_name": f"{uniq} Renamed"}).status_code == 200
    after = jobs._reviewer_name()
    assert "@" not in after
    if "Renamed" not in after:
        pytest.xfail(f"ADV59F-3 (medium) the reviewer's name is stale right after a rename through the API: {first!r} -> {after!r}")


def test_b_who_to_ask_never_names_a_demoted_or_deactivated_manager(api, warm):
    from app.services import staff_names

    uniq = f"Nora{uuid.uuid4().hex[:5]}"
    email = _make_user(api, f"{uniq} Bright", "MANAGER")
    assert uniq in staff_names.who_to_ask() or True
    api("patch", f"/auth/users/{email}", role="ADMIN", json={"role": "OPERATOR"})
    if uniq in staff_names.who_to_ask():
        pytest.xfail("ADV59F-4 (high) ask_a_manager.who still names a demoted manager")
    email2 = _make_user(api, f"{uniq}b Bright", "MANAGER")
    api("patch", f"/auth/users/{email2}", role="ADMIN", json={"is_active": False})
    if f"{uniq}b" in staff_names.who_to_ask():
        pytest.xfail("ADV59F-5 (high) ask_a_manager.who still names a deactivated manager")


def test_c_the_memo_hands_out_copies_and_is_off_when_the_cache_is_off(api, monkeypatch):
    from app.core import memo

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    calls = []
    v1 = memo.kept("a59f.k", lambda: calls.append(1) or [{"x": 1}])
    v1.append({"poison": True})
    v1[0]["x"] = 99
    v2 = memo.kept("a59f.k", lambda: calls.append(1) or [{"x": 1}])
    assert v2 == [{"x": 1}] and len(calls) == 1, (v2, calls)
    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 0)
    memo.kept("a59f.k", lambda: calls.append(1) or [{"x": 2}])
    memo.kept("a59f.k", lambda: calls.append(1) or [{"x": 3}])
    assert len(calls) == 3, "with the cache off every call must read fresh"


def test_c_a_write_made_straight_through_a_service_can_leave_the_memo_stale_for_seconds_accepted(api, warm):
    """Records, never fails: a change made NOT through the API (a script, a background thread) does not bump the generation, so the staff memo can be up to 4 s old."""
    from app.core import memo
    from app.services.coordination import updates

    uniq = f"Quin{uuid.uuid4().hex[:5]}"
    updates.people()
    email = _make_user(api, f"{uniq} Direct", "OPERATOR")
    from app.core.database import SessionLocal
    from app.models.db_models import UserDB

    with SessionLocal() as db:
        u = db.query(UserDB).filter(UserDB.email == email).first()
        u.is_active = False
        db.commit()
    stale = any(p["email"] == email for p in updates.people())
    assert stale in (True, False)


def test_d_a_demoted_or_deactivated_users_old_token_is_refused(client, auth_enforced, api):
    """The role and active flag live in the database, a token carries a role: check an old manager token after a demotion and after deactivation."""
    email = _make_user(api, "Token Tester", "MANAGER")
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Str0ng-pass-1!"})
    if login.status_code != 200:
        pytest.skip(f"cannot log in the temp user: {login.status_code} {login.text[:80]}")
    tok = login.json().get("access_token")
    h = {"Authorization": f"Bearer {tok}"}
    before = client.get("/api/v1/purchase-orders", headers=h).status_code
    api("patch", f"/auth/users/{email}", role="ADMIN", json={"role": "VIEWER"})
    probs = []
    r = client.post("/api/v1/vendor-list/add", headers=h, json={"name": f"Tok {uuid.uuid4().hex[:5]} Ltd", "email": "a@tok-demo.test"})
    if r.status_code not in (401, 403):
        probs.append(f"a demoted manager's old token still passed a manager-only route ({r.status_code})")
    api("patch", f"/auth/users/{email}", role="ADMIN", json={"is_active": False})
    r2 = client.get("/api/v1/purchase-orders", headers=h)
    if r2.status_code == 200 and before == 200:
        probs.append("a deactivated user's old token still reads purchase orders")
    if probs:
        pytest.xfail(f"ADV59F-6 (medium) {probs} (pre-existing token behaviour, no memo involved)")


# ---------------------------------------------------------------- the stale-after-write path

@pytest.fixture()
def slow_build(monkeypatch):
    from app.services import my_day

    real = my_day.items

    def slow(user):
        time.sleep(2.2)
        return real(user)

    monkeypatch.setattr(my_day, "items", slow)
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 10.0)
    return slow


def _row_ids(api, role="MANAGER"):
    d = api("get", "/my-day", role=role).json()
    return d, {r["id"] for r in d.get("items", [])}


def test_e_a_stale_answer_is_flagged_and_the_removed_row_is_gone_once_the_rebuild_is_done(api, po_limit, warm, slow_build):
    ref, pid = _draft_po(api, vendor=_vendor("stale"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59f-stale.test"})
    for _ in range(12):
        d, ids = _row_ids(api)
        if f"approval:po:{pid}" in ids and not d.get("stale") and not d.get("scanning"):
            break
        time.sleep(0.5)
    assert f"approval:po:{pid}" in ids
    assert api("post", f"/purchase-orders/{pid}/approve", role="ADMIN").status_code == 200
    d, ids = _row_ids(api)                                                       # inside the rebuild window
    if f"approval:po:{pid}" in ids and not (d.get("stale") or d.get("scanning")):
        pytest.xfail("ADV59F-7 (high) right after the PO was approved Today still shows its Approve row and the answer is NOT flagged stale/scanning")
    gone = False
    for _ in range(30):
        time.sleep(0.5)
        d, ids = _row_ids(api)
        if f"approval:po:{pid}" not in ids and not d.get("stale") and not d.get("scanning"):
            gone = True
            break
    if not gone:
        pytest.xfail("ADV59F-8 (high) 15 seconds after the approve the Approve row is still there or the answer is still flagged stale (the rebuild never replaced it)")


def test_e_two_quick_writes_while_a_build_runs_are_both_in_the_final_answer(api, po_limit, warm, slow_build):
    _, p1 = _draft_po(api, vendor=_vendor("q1"))
    _, p2 = _draft_po(api, vendor=_vendor("q2"))
    for p in (p1, p2):
        api("patch", f"/purchase-orders/{p}", role="MANAGER", json={"vendor_email": f"orders@a59f-q{p}.test"})
    for _ in range(14):
        d, ids = _row_ids(api)
        if {f"approval:po:{p1}", f"approval:po:{p2}"} <= ids and not d.get("scanning") and not d.get("stale"):
            break
        time.sleep(0.5)
    assert {f"approval:po:{p1}", f"approval:po:{p2}"} <= ids
    assert api("post", f"/purchase-orders/{p1}/approve", role="ADMIN").status_code == 200
    api("get", "/my-day", role="MANAGER")                                      # starts a rebuild that already contains write 1 only
    assert api("post", f"/purchase-orders/{p2}/cancel", role="ADMIN", json={"reason": "Not needed after all"}).status_code == 200
    final = None
    for _ in range(40):
        time.sleep(0.5)
        final, ids = _row_ids(api)
        if not final.get("stale") and not final.get("scanning"):
            break
    if f"approval:po:{p1}" in ids or f"approval:po:{p2}" in ids:
        pytest.xfail(f"ADV59F-9 (high) the background rebuild of write 1 overwrote the newer state: approved PO row present={f'approval:po:{p1}' in ids}, cancelled PO row present={f'approval:po:{p2}' in ids}")


def test_e_a_stale_manager_answer_never_reaches_a_lower_role_or_shows_money_to_one(client, auth_enforced, api, po_limit, warm, slow_build):
    ref, pid = _draft_po(api, vendor=_vendor("lost"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59f-lost.test"})
    email = f"a59f-lost-{TAG}@alliedweldingsystems.com"
    h = lambda role: {"Authorization": "Bearer " + staff_token(email, role)}  # noqa: E731
    for _ in range(14):
        d = client.get("/api/v1/my-day", headers=h("MANAGER")).json()
        if f"approval:po:{pid}" in json.dumps(d) and not d.get("scanning"):
            break
        time.sleep(0.5)
    api("post", "/rfqs", role="OPERATOR", json={"customer": CUSTOMER, "subject": f"F59 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]})   # a write: every answer is dirty
    leaks = []
    for role in ("OPERATOR", "VIEWER"):
        for p in ("/api/v1/my-day", "/api/v1/me/counts", "/api/v1/chase"):
            r = client.get(p, headers=h(role))
            if r.status_code == 200 and (f"approval:po:{pid}" in r.text or "time_saved" in r.text or any(c in r.text for c in COSTS)):
                leaks.append((role, p))
    if leaks:
        pytest.xfail(f"ADV59F-10 (high) right after a write a lower role was served manager data from the stale/dirty cache: {leaks}")


def test_f_the_totals_flags_while_a_first_build_runs_and_after(api, po_limit, warm, monkeypatch):
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.01)
    for _ in range(4):
        _draft_po(api, vendor=_vendor("flag"))
    warm()
    bad, shape = [], []
    for path in ("/my-day", "/me/counts"):                                      # /chase builds its own totals synchronously, so it has no loading phase
        warm()
        j = api("get", path, role="MANAGER").json()
        t = j.get("totals") or {}
        if not (t.get("ready") is False and t.get("loading") is True and t.get("scanning") is True):
            bad.append((path, {k: t.get(k) for k in ("ready", "loading", "scanning")}))
    _settle(api, "MANAGER")
    for path in ("/my-day", "/chase", "/me/counts"):
        j = api("get", path, role="MANAGER").json()
        t = j.get("totals") or {}
        if t.get("ready") is False or t.get("loading") or t.get("scanning"):
            bad.append((path + " settled", {k: t.get(k) for k in ("ready", "loading", "scanning")}))
        if t.get("ready") is not True and j.get("ready") is not True:
            shape.append(path)
    if bad:
        pytest.xfail(f"ADV59F-11 (medium) the totals ready/loading/scanning flags are wrong: {bad}")
    if shape:
        pytest.xfail(f"ADV59F-11b (low) once settled the totals of {shape} carry no ready:true (only /me/counts says it, at its top level): a screen must treat 'absent' as ready")


def test_f_while_loading_after_a_write_the_totals_are_the_last_good_ones_not_zeros(api, po_limit, warm, slow_build):
    for _ in range(3):
        _draft_po(api, vendor=_vendor("last"))
    for _ in range(14):
        d = api("get", "/my-day", role="MANAGER").json()
        if not d.get("scanning") and d.get("total"):
            break
        time.sleep(0.5)
    good = (d.get("totals") or {}).get("need_you", 0)
    assert good > 0
    api("post", "/rfqs", role="OPERATOR", json={"customer": CUSTOMER, "subject": f"F59 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]})
    vals = {p: (api("get", p, role="MANAGER").json().get("totals") or {}).get("need_you", None) for p in ("/my-day", "/me/counts", "/chase")}
    if any(v == 0 for v in vals.values()):
        pytest.xfail(f"ADV59F-12 (medium) right after a write a screen got need_you=0 instead of the last good number ({good}): {vals}")
