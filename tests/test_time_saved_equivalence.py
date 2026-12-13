"""time_saved: the shared (one build) path gives exactly the per-job path's numbers and words, per job and overall, on a 100-job fixture and on the demo; and two roles building at once never share rows.
The expectation is worked out here, from each job's own checklist read one job at a time. Temp DB only."""
import threading
import uuid

import pytest

from app.config import settings
from app.core import memo
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, JobDB
from app.services import my_day, time_saved
from app.services.coordination import jobs, purchase_orders, rfqs
from tests.test_adversary_po import BOSS
from tests.test_po_sent_by_hand import OP


@pytest.fixture(autouse=True)
def _gate_off(monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)


def _make_jobs(n: int):
    made = []
    tag = uuid.uuid4().hex[:5]
    for i in range(n):
        r = rfqs.create({"customer": f"Eq Co {tag} {i % 7}", "subject": f"eq {tag} {i}", "items": [{"description": "liner", "quantity": 1 + i % 4}]}, OP, announce=False)
        j = jobs.from_rfq(r["id"], BOSS)
        if i % 2 == 0:
            jobs.approve_design(j["ref"], BOSS)
        if i % 3 == 0:
            purchase_orders.create(j["ref"], f"Eq Vendor {tag} {i % 5}", OP, lines=[{"description": "liner", "quantity": 1, "unit_cost": 10 + i, "revision": "A"}])
        if i % 2 == 1 or i % 5 == 0:                                                  # "Ask vendors for a price" becomes a done step when a request for quote has been made for the job
            with SessionLocal() as db:
                db.add(AssistantActionDB(user_email=OP["email"], user_role="OPERATOR", tool="send_email", summary="Request for quote (eq)",
                                         args={"to": f"v{i}@vendor-example.test", "subject": f"Request for quote {tag}-{i}", "body": "x", "_job_id": j["id"]}))
                db.commit()
        made.append(j["ref"])
    return made


def _expected(refs, show_minutes: bool):
    """Per-job path: each job's own full view, one at a time; the sums and the sentence are built here from those checklists."""
    mins = time_saved._minutes()
    prepared = by_hand = saved = n = 0
    per_job = {}
    for ref in refs:
        v = jobs.get(ref)
        cl = [s for s in (v.get("checklist") or []) if s.get("state") != "skipped"]
        if v.get("stage") == "CLOSED" or not v.get("checklist"):
            continue
        done = [s for s in cl if s.get("state") == "done"]
        per_job[ref] = (len(done), len(cl) - len(done), len(cl), (f"Prepared for you: {', '.join(str(s.get('label') or s.get('key')).strip().lower() for s in done)} ({len(done)} of {len(cl)} steps)" if done else None))
        prepared += len(done)
        by_hand += len(cl) - len(done)
        saved += sum(mins.get(s["key"], 0) for s in done)
        n += 1
    text = (f"Across {n} open job{'s' if n != 1 else ''}: {prepared} steps prepared for you, {by_hand} still to do by hand." if prepared else None)
    if show_minutes:
        text = f"Across {n} open job{'s' if n != 1 else ''}: {prepared} steps prepared for you, {time_saved._say(saved)} of typing saved."
    return per_job, {"jobs": n, "steps_prepared": prepared, "steps_by_hand": by_hand, "text": text}


@pytest.mark.parametrize("show_minutes", [False, True])
def test_the_shared_path_equals_the_per_job_path_on_a_hundred_jobs(monkeypatch, show_minutes):
    monkeypatch.setattr(settings, "TIME_SAVED_SHOW_MINUTES", show_minutes)
    monkeypatch.setattr(settings, "TIME_SAVED_KEEP_SECONDS", 0.0)
    _make_jobs(100)
    with SessionLocal() as db:                                                    # every job in the database, read straight from the table (earlier tests' jobs too)
        refs = [r for (r,) in db.query(JobDB.ref).filter(JobDB.retired_at.is_(None))]
    assert len(refs) >= 100
    per_job, want = _expected(refs, show_minutes)
    assert want["jobs"] >= 90 and want["steps_prepared"] > 0                      # the fixture really has jobs with steps done and steps left
    got = time_saved._overall(limit=500)                                          # the shared path: one build, every job read in one go
    mine = {k: v for k, v in got.items() if k in want}
    assert mine == want, (mine, want)
    with memo.scope():                                                            # and inside a screen build, where the lookups are shared
        again = time_saved._overall(limit=500)
    assert {k: v for k, v in again.items() if k in want} == want
    for ref, (p, h, t, text) in per_job.items():                                  # per job: the job list's own checklist gives the same words
        c = time_saved.for_checklist(jobs.get(ref)["checklist"])
        assert (c["steps_prepared"], c["steps_by_hand"], c["steps_total"]) == (p, h, t)
        if show_minutes:                                                           # minutes mode: the words are built here from the same checklist
            mins = time_saved._minutes()
            cl = [x for x in jobs.get(ref)["checklist"] if x.get("state") != "skipped"]
            done = [x for x in cl if x.get("state") == "done"]
            assert c["text"] == f"{len(done)} of {len(cl)} steps prepared for you: {time_saved._say(sum(mins.get(x['key'], 0) for x in done))} of typing saved."
        else:
            assert c["text"] == text


_MONEY = ("amount", "price", "cost", "revenue")


def _money_keys(obj, path="row"):
    """Every key anywhere in the row (recursively) that names money: amount, price, cost, revenue (as part of the key) or a bare total."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k).lower()
            if ks == "total" or any(w in ks for w in _MONEY):
                found.append(f"{path}.{k}")
            found += _money_keys(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            found += _money_keys(v, f"{path}[{i}]")
    return found


@pytest.mark.parametrize("cache_seconds", [0, 20])
def test_two_roles_building_at_once_never_share_rows(monkeypatch, cache_seconds):
    from app.services import today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", cache_seconds)           # 0: every call builds its own; 20: the shared entry is ON
    today_cache.clear()
    _make_jobs(12)                                                                 # some jobs with drafts waiting for a manager's OK
    mgr = {"email": "eq-mgr@alliedweldingsystems.com", "role": "MANAGER"}
    ops = {"email": "eq-ops@alliedweldingsystems.com", "role": "OPERATOR"}
    base_m = {r["id"] for r in my_day.items(mgr)["items"]}
    base_o = {r["id"] for r in my_day.items(ops)["items"]}
    assert any(str(k).startswith("approval:po:") for k in base_m) and not any(str(k).startswith("approval:po:") for k in base_o)        # approvals are the manager's alone
    today_cache.clear()
    bad = []

    def run(user, base, tag):
        for _ in range(4):
            got = my_day.items_cached(user)
            keys = {r["id"] for r in got["items"]}
            if keys != base:
                bad.append((tag, sorted(keys ^ base)[:3]))
            if tag == "ops":
                leaks = [m for r in got["items"] for m in _money_keys(r)]
                if leaks:
                    bad.append((tag, "money key", leaks[:3]))

    ts = [threading.Thread(target=run, args=(mgr, base_m, "mgr")), threading.Thread(target=run, args=(ops, base_o, "ops")),
          threading.Thread(target=run, args=(mgr, base_m, "mgr")), threading.Thread(target=run, args=(ops, base_o, "ops"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    today_cache.clear()
    assert not bad, bad
    assert memo._scope.get() is None                                                # no build's lookups outlive it


_DEMO_CHECK = r"""
import json
from app.core.database import SessionLocal
from app.models.db_models import JobDB
from app.services import time_saved
from app.services.coordination import jobs

with SessionLocal() as db:
    refs = [r for (r,) in db.query(JobDB.ref).filter(JobDB.retired_at.is_(None))]
prepared = by_hand = n = 0
for ref in refs:                                                    # the per-job path, one job at a time
    v = jobs.get(ref)
    if v.get("stage") == "CLOSED" or not v.get("checklist"):
        continue
    t = time_saved.for_checklist(v["checklist"])
    prepared += t["steps_prepared"]; by_hand += t["steps_by_hand"]; n += 1
want_text = f"Across {n} open job{'s' if n != 1 else ''}: {prepared} steps prepared for you, {by_hand} still to do by hand." if prepared else None
got = time_saved._overall(500)                                      # the shared path
print(json.dumps({"n": n, "jobs": len(refs), "want": [n, prepared, by_hand, want_text], "got": [got["jobs"], got["steps_prepared"], got["steps_by_hand"], got["text"]]}))
"""


def test_the_shared_path_equals_the_per_job_path_on_the_demo(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    from scripts import demo_seed

    root = Path(__file__).resolve().parent.parent
    db = tmp_path / "demo.db"
    r = subprocess.run([sys.executable, str(root / "scripts" / "demo_seed.py"), "--db", str(db)], cwd=root, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-400:]
    env = {**os.environ, **demo_seed.demo_env(demo_seed._paths(db))}
    out = subprocess.run([sys.executable, "-c", _DEMO_CHECK], cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-600:]
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["n"] >= 5 and data["want"][1] > 0, data                         # the demo has open jobs with steps done
    assert data["got"] == data["want"], data
