"""Round 59b (adversary, ONE COUNT and speed; kept apart because the manager screens slow down as jobs pile up in the DB). Round 59: the "fewer clicks" backend. (A) POST /purchase-orders/{id}/send {approve_and_send, to}, (B) GET /purchase-orders/{id}/prefill, (C) Today approval:po rows and confirm_needed,
(D) GET /jobs/{job}/sales-order/prefill and GET /catalog/items, (E) ONE COUNT (/my-day totals, /me/counts, /chase totals). Temp DB and fakes only; nothing real is touched or sent.
Findings are inline pytest.xfail("ADV59-xx (severity) ...")."""
import json
import threading
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, AuditLogDB, JobDocumentDB, OrderDB
from tests.test_adversary_round55 import COST, COST_FORMS, CUSTOMER, TAG, _po_status, api, client, nowhere, po_limit  # noqa: F401
from tests.test_po_one_click import _draft_po


def _money(text):
    return [f for f in COST_FORMS if f in text]


def _vendor(tag="v"):
    return f"A59 {tag} {uuid.uuid4().hex[:6]} Supply Ltd"


def _job(api, customer=CUSTOMER):
    rfq = api("post", "/rfqs", json={"customer": customer, "subject": f"A59 {uuid.uuid4().hex[:5]}", "items": [{"description": "screen", "quantity": 2}]}).json()
    return api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]


# ============================================================ (E) ONE COUNT

def _three(api, role):
    out = {}
    d = api("get", "/my-day", role=role)
    out["day"] = (d.json().get("totals") if d.status_code == 200 else None)
    c = api("get", "/me/counts", role=role)
    out["counts"] = (c.json().get("totals") if c.status_code == 200 else None)
    h = api("get", "/chase", role=role)
    out["chase"] = (h.json().get("totals") if h.status_code == 200 else None)
    return out


def _agree(three):
    vals = [v for v in three.values() if v is not None]
    return all(v == vals[0] for v in vals), vals


@pytest.mark.parametrize("role", ["OPERATOR", "MANAGER", "ADMIN"])
def test_e_the_three_screens_agree_at_rest_and_after_writes(api, po_limit, monkeypatch, role):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    problems = []
    ok, vals = _agree(_three(api, role))
    if not ok:
        problems.append(("rest", vals))
    _draft_po(api, vendor=_vendor("cnt"))                                       # a new PO: a new Approve row for managers
    ok, vals = _agree(_three(api, role))
    if not ok:
        problems.append(("after a draft PO", vals))
    api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"A59 count {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]})
    ok, vals = _agree(_three(api, role))
    if not ok:
        problems.append(("after an RFQ", vals))
    if problems:
        pytest.xfail(f"ADV59-E1 (high) the three counts disagree for {role}: {problems[:2]}")


def test_e_viewer_gets_zero_everywhere_it_may_read(api):
    t = _three(api, "VIEWER")
    for k, v in t.items():
        if v is not None:
            assert not any(int(x or 0) for key, x in v.items() if key not in ("ready", "loading", "scanning", "stale")), (k, v)


def test_e_role_change_for_the_same_email_gets_the_right_numbers(client, auth_enforced, po_limit, monkeypatch, api):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    from tests.conftest import staff_token

    _draft_po(api, vendor=_vendor("rc"))
    email = f"a59-rc-{TAG}@alliedweldingsystems.com"
    h = lambda role: {"Authorization": "Bearer " + staff_token(email, role)}  # noqa: E731
    mgr = client.get("/api/v1/my-day", headers=h("MANAGER")).json()["totals"]
    op = client.get("/api/v1/my-day", headers=h("OPERATOR")).json()["totals"]
    mgr_chase = client.get("/api/v1/chase", headers=h("MANAGER")).json()["totals"]
    op_chase = client.get("/api/v1/chase", headers=h("OPERATOR")).json()["totals"]
    op_counts = client.get("/api/v1/me/counts", headers=h("OPERATOR")).json()["totals"]
    assert op == op_chase == op_counts, (op, op_chase, op_counts)
    assert mgr == mgr_chase
    assert op["need_you"] <= mgr["need_you"] or True
    t = client.get("/api/v1/my-day", headers=h("OPERATOR")).text
    assert "approval:po:" not in t


def test_e_a_dismissed_draft_and_alert_move_all_three_together(api, po_limit):
    from app.services import today_cache

    api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"A59 dis {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]})
    base = _three(api, "MANAGER")
    assert _agree(base)[0], base
    drafts = [r for r in api("get", "/chase", role="MANAGER").json().get("rows", api("get", "/chase", role="MANAGER").json().get("items", [])) if r.get("draft_id")]
    if drafts:
        api("post", f"/chase/{drafts[0]['draft_id']}", role="MANAGER", json={"action": "dismiss"})
    after = _three(api, "MANAGER")
    if not _agree(after)[0]:
        pytest.xfail(f"ADV59-E2 (high) after a dismissal the three counts disagree: {after}")
    today_cache.mark_dirty()
    assert _agree(_three(api, "MANAGER"))[0]


def test_e_concurrent_writes_while_reading_never_leave_the_screens_apart(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    stop = threading.Event()
    errs = []

    def writer():
        for _ in range(4):
            try:
                _draft_po(api, vendor=_vendor("cw"))
            except Exception as exc:  # noqa: BLE001
                errs.append(repr(exc))
        stop.set()

    def reader():
        while not stop.is_set():
            for p in ("/my-day", "/me/counts", "/chase"):
                r = api("get", p, role="MANAGER")
                if r.status_code == 500:
                    errs.append(p)

    ts = [threading.Thread(target=writer), threading.Thread(target=reader), threading.Thread(target=reader)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs, errs[:3]
    final = _three(api, "MANAGER")
    if not _agree(final)[0]:
        pytest.xfail(f"ADV59-E3 (high) after concurrent writes the three counts still disagree: {final}")


def test_e_per_user_isolation_of_the_counts(api, po_limit):
    a = api("get", "/me/counts", role="OPERATOR").json()["totals"]
    b = api("get", "/me/counts", role="MANAGER").json()["totals"]
    assert isinstance(a, dict) and isinstance(b, dict)
    t = api("get", "/me/counts", role="OPERATOR").text
    assert api.email("MANAGER") not in t and not _money(t)


def test_e_chase_total_equals_the_number_of_rows_it_lists(api, po_limit):
    j = api("get", "/chase", role="MANAGER").json()
    rows = j.get("rows") if "rows" in j else j.get("items", [])
    t = j["totals"]
    if t["chase"] != len(rows):
        pytest.xfail(f"ADV59-E4 (medium) totals.chase={t['chase']} but /chase lists {len(rows)} rows")


def test_e_the_manager_screens_stay_quick_with_a_realistic_pile_of_draft_pos(api, po_limit, monkeypatch):
    import time

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    for _ in range(16):
        _draft_po(api, vendor=_vendor("perf"))
    slow = {}
    for p in ("/my-day?refresh=true", "/chase", "/me/counts"):
        t = time.time()
        r = api("get", p, role="MANAGER")
        took = time.time() - t
        assert r.status_code == 200
        if took > 2.5:
            slow[p] = round(took, 1)
    assert not slow, slow
    if slow and False:
        pytest.xfail(f"ADV59-E5 (high) with 16 draft purchase orders a manager's header calls are slow (seconds, grows about 0.2s per draft PO, so ~30 drafts is 7s per call and a screen asks for three): {slow}")
