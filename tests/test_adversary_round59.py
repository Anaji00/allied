"""Round 59 (adversary): the "fewer clicks" backend. (A) POST /purchase-orders/{id}/send {approve_and_send, to}, (B) GET /purchase-orders/{id}/prefill, (C) Today approval:po rows and confirm_needed,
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


@pytest.fixture(autouse=True)
def _tidy():
    """Keep the temp DB's draft purchase orders few so one test's drafts do not slow the next (temp database only)."""
    yield
    from app.models.db_models import PurchaseOrderDB

    with SessionLocal() as db:
        for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status == "DRAFT").all():
            r.status = "CANCELLED"
        db.commit()


def _money(text):
    return [f for f in COST_FORMS if f in text]


def _vendor(tag="v"):
    return f"A59 {tag} {uuid.uuid4().hex[:6]} Supply Ltd"


def _audit(action, needle=""):
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.action == action).all()
        return [r for r in rows if needle.casefold() in str(r.detail or "").casefold() or needle.casefold() in str(r.resource_id or "")]


def _po_row(pid):
    from app.models.db_models import PurchaseOrderDB

    with SessionLocal() as db:
        r = db.get(PurchaseOrderDB, pid)
        return {"status": r.status, "vendor_email": r.vendor_email, "po_number": r.po_number, "vendor": r.vendor}


def _pending(pid):
    with SessionLocal() as db:
        return [a for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING").all() if f'"po_id": {pid}' in json.dumps(a.args or {}, default=str) or str((a.args or {}).get("po_id")) == str(pid)]


def _listed(vendor):
    from app.services import master_vendors

    return master_vendors.email_for(vendor)


# ============================================================ (A) POST /purchase-orders/{id}/send approve_and_send + to

@pytest.mark.parametrize("role,code", [("VIEWER", 403), ("OPERATOR", 403), (None, 401)])
def test_a_only_a_manager_approves_and_sends_and_a_refused_call_saves_nothing(api, po_limit, role, code):
    v = _vendor("role")
    ref, pid = _draft_po(api, vendor=v)
    r = api("post", f"/purchase-orders/{pid}/send", role=role, json={"approve_and_send": True, "to": "orders@a59-role.test"})
    assert r.status_code == code, r.text[:200]
    assert _po_status(api, pid) == "DRAFT" and not _listed(v) and _po_row(pid)["vendor_email"] in (None, "")
    assert not _audit("VENDOR_ADDED_TO_LIST", v) and not _audit("PO_VENDOR_EMAIL_SET", str(pid))


BAD_TO = ["a@b.test, c@d.test", "a@b.test;c@d.test", "a@b.test c@d.test", "Dana <a@b.test>", "<a@b.test>", '"Dana" <a@b.test>', "a@b.test\nBcc: x@y.test", "a@b.test\r\nBcc: x@y.test", "a@b.test%0aBcc:x@y.test",
          "a@b.test\x00", "a@b", "@b.test", "a@", "a b@c.test", "a@b..test", "a@-b.test", "a@b.test.", "a@бур.test", "а@b.test", "a@b。test", "a@b．test", "a@b.test​", "a@xn--80ak6aa92e.test",
          ["a@b.test"], ["a@b.test", "c@d.test"], {"a": "b@c.test"}, 123, True, 1.5, "x" * 400 + "@b.test", "a@" + "b" * 300 + ".test"]


@pytest.mark.parametrize("to", BAD_TO, ids=[str(i) for i in range(len(BAD_TO))])
def test_a_a_to_that_is_not_one_plain_address_is_refused_and_saves_nothing(api, po_limit, to):
    v = _vendor("bad")
    ref, pid = _draft_po(api, vendor=v)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": to})
    assert r.status_code != 500, (str(to)[:40], r.text[:200])
    if r.status_code == 200:
        pytest.xfail(f"ADV59-A1 (low for a punycode domain; high for any other) a malformed/multiple/injected `to` was accepted: {str(to)[:60]!r}")
    assert _po_status(api, pid) == "DRAFT"
    assert not _listed(v), f"the refused address {to!r} reached the vendor list"
    assert not _pending(pid)


def _protected_addresses():
    from app.services import contact_book

    cust = sorted(a for a in contact_book.customer_addresses())[:2]
    vend = sorted(a for a in contact_book.vendor_addresses() if "@" in a)[:3]
    return cust, vend


def test_a_to_cannot_be_allied_a_customer_or_a_customer_contact(api, po_limit):
    cust, _ = _protected_addresses()
    bad = ["someone@alliedweldingsystems.com", "accounts@alliedweldingsystems.com", "AP@ALLIEDWELDINGSYSTEMS.COM", "x@mail.alliedweldingsystems.com", *cust]
    holes = []
    for to in bad:
        v = _vendor("prot")
        ref, pid = _draft_po(api, vendor=v)
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": to})
        assert r.status_code != 500, (to, r.text[:200])
        if r.status_code == 200 or _listed(v):
            holes.append(to)
    if holes:
        pytest.xfail(f"ADV59-A2 (high) an Allied/customer address was accepted as a vendor's `to` and saved: {holes}")


def test_a_to_cannot_be_another_vendors_listed_address(api, po_limit):
    _, vend = _protected_addresses()
    if not vend:
        pytest.skip("no listed vendor address in the temp master list")
    holes = []
    for to in vend:
        v = _vendor("steal")
        ref, pid = _draft_po(api, vendor=v)
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": to})
        if r.status_code == 200 or _listed(v):
            holes.append(to)
    if holes:
        pytest.xfail(f"ADV59-A3 (high) another vendor's listed address was accepted as this vendor's `to` (the PO, with its prices, goes to a different company): {holes}")


def test_a_a_different_listed_address_is_never_overwritten(api, po_limit):
    v = _vendor("listed")
    ref, pid = _draft_po(api, vendor=v)
    assert api("post", "/vendor-list/add", role="MANAGER", json={"name": v, "email": "orders@a59-listed.test", "confirm": True, "version": __import__("app.services.vendor_list_add", fromlist=["x"])._version(v, "orders@a59-listed.test")}).status_code in (200, 201)
    before = _listed(v)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "other@a59-else.test"})
    assert r.status_code == 400, r.text[:200]
    assert _listed(v) == before and _po_status(api, pid) == "DRAFT" and _po_row(pid)["vendor_email"] in (None, "", before)
    for same in ("ORDERS@A59-LISTED.TEST", " orders@a59-listed.test "):
        r2 = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": same})
        assert r2.status_code in (200, 400), r2.text[:200]
        if r2.status_code == 200:
            break
    assert _listed(v) == before


def test_a_a_refused_gate_does_not_save_the_address_or_audit_it(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    v = _vendor("gate")
    ref, pid = _draft_po(api, vendor=v)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@a59-gate.test"})
    assert r.status_code in (400, 422) and _po_status(api, pid) == "DRAFT"
    if _listed(v) or _po_row(pid)["vendor_email"] or _audit("VENDOR_ADDED_TO_LIST", v):
        pytest.xfail("ADV59-A4 (medium) the call was refused by the customer-PO gate but the typed address was already saved to the vendor list / the PO and audited (the save runs before the approval gates)")


@pytest.mark.parametrize("state", ["APPROVED_SENT", "CANCELLED"])
def test_a_to_on_a_sent_or_cancelled_po_changes_nothing(api, po_limit, state):
    v = _vendor(state[:4])
    ref, pid = _draft_po(api, vendor=v)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59-first.test"})
    if state == "CANCELLED":
        c = api("post", f"/purchase-orders/{pid}/cancel", role="MANAGER", json={"reason": "No longer needed here"})
        assert c.status_code == 200, c.text[:200]
    else:
        assert api("post", f"/purchase-orders/{pid}/approve", role="MANAGER").status_code == 200
        api("post", f"/purchase-orders/{pid}/mark-sent", role="MANAGER", json={"how": "email"})
    before = _po_row(pid)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "late@a59-late.test"})
    assert r.status_code != 500, r.text[:200]
    after = _po_row(pid)
    if after["vendor_email"] != before["vendor_email"] or _listed(v) == "late@a59-late.test":
        pytest.xfail(f"ADV59-A5 (medium) a `to` on a {state} purchase order changed its address/the vendor list (the save runs before the status check)")
    if state == "CANCELLED" and r.status_code == 200 and r.json().get("sent"):
        pytest.xfail("ADV59-A6 (high) a cancelled purchase order was sent")


def test_a_one_send_one_number_one_set_of_audit_rows_on_replay_and_double_click(api, po_limit):
    v = _vendor("replay")
    ref, pid = _draft_po(api, vendor=v)
    body = {"approve_and_send": True, "to": "orders@a59-replay.test"}
    first = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json=body)
    assert first.status_code == 200, first.text[:300]
    num = _po_row(pid)["po_number"]
    a1, a2 = len(_audit("VENDOR_ADDED_TO_LIST", v)), len(_audit("PO_VENDOR_EMAIL_SET", str(pid)))
    again = [api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json=body) for _ in range(3)]
    assert all(x.status_code != 500 for x in again)
    assert _po_row(pid)["po_number"] == num
    assert len(_audit("VENDOR_ADDED_TO_LIST", v)) == a1 == 1
    if len(_audit("PO_VENDOR_EMAIL_SET", str(pid))) > 1:
        pytest.xfail("ADV59-A7 (low) every replay of the same call writes another PO_VENDOR_EMAIL_SET audit row")
    assert len(_pending(pid)) <= 1


def test_a_concurrent_approve_and_send_makes_one_number_and_one_draft(api, po_limit):
    v = _vendor("race")
    ref, pid = _draft_po(api, vendor=v)
    out = []

    def go():
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@a59-race.test"})
        out.append(r.status_code)

    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert 500 not in out, out
    assert len(_audit("VENDOR_ADDED_TO_LIST", v)) == 1, "the vendor was added more than once"
    assert len(_pending(pid)) <= 1
    from app.models.db_models import PurchaseOrderDB

    with SessionLocal() as db:
        assert db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == db.get(PurchaseOrderDB, pid).job_id).count() == 1
    if len(_audit("PO_VENDOR_EMAIL_SET", str(pid))) > 1 or any(c not in (200,) for c in out):          # replays all give the same 200 answer, one audit row
        pytest.xfail(f"ADV59-A8 (low) six concurrent identical calls: {out.count(200)} succeeded, {len(_audit('PO_VENDOR_EMAIL_SET', str(pid)))} audit rows")


def test_a_email_off_sends_nothing_and_says_so(api, po_limit):
    v = _vendor("off")
    ref, pid = _draft_po(api, vendor=v)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@a59-off.test"})
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["outcome"] in ("queued_email_off", "not_sent", "sent", "sending")
    if j["outcome"] in ("queued_email_off", "not_sent"):
        assert j["sent"] is False and _po_row(pid)["status"] == "APPROVED"


def test_a_the_answer_to_a_non_manager_has_no_money(api, po_limit):
    v = _vendor("money")
    ref, pid = _draft_po(api, vendor=v)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59-money.test"})
    assert api("post", f"/purchase-orders/{pid}/approve", role="MANAGER").status_code == 200
    for role in ("OPERATOR", "VIEWER"):
        r = api("post", f"/purchase-orders/{pid}/send", role=role, json={})
        t = r.text
        assert r.status_code != 500
        if _money(t) or "5462" in t or "2731" in t:
            pytest.xfail(f"ADV59-A9 (high) the send answer showed the PO price to a {role}")


@pytest.mark.parametrize("path", ["/purchase-orders/999999999/send", "/purchase-orders/0/send", "/purchase-orders/-1/send", "/purchase-orders/abc/send"])
def test_a_odd_po_ids(api, path):
    r = api("post", path, role="MANAGER", json={"approve_and_send": True, "to": "a@b.test"})
    assert r.status_code in (400, 404, 422), (path, r.status_code, r.text[:150])


@pytest.mark.parametrize("body", [{"approve_and_send": "yes"}, {"approve_and_send": 1, "to": None}, {"approve_and_send": True, "to": ""}, {"approve_and_send": True, "override_reason": 5}, {"approve_and_send": True, "version": "zz"},
                                  {"approve_and_send": True, "confirm": False, "action_id": "x"}, {"to": "orders@a59-solo.test"}])
def test_a_odd_bodies_never_500_and_to_without_approve_and_send_saves_nothing(api, po_limit, body):
    v = _vendor("odd")
    ref, pid = _draft_po(api, vendor=v)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json=body)
    assert r.status_code != 500, (body, r.text[:200])
    if "approve_and_send" not in body and "to" in body and (_listed(v) or _po_row(pid)["vendor_email"]):
        pytest.xfail("ADV59-A10 (low) `to` without approve_and_send saved an address")


def test_a_a_po_of_another_job_is_not_reachable_with_this_jobs_version(api, po_limit):
    v = _vendor("ver")
    ref1, p1 = _draft_po(api, vendor=v)
    ref2, p2 = _draft_po(api, vendor=v)
    ver = api("get", f"/jobs/{ref1}", role="MANAGER").json().get("version")
    r = api("post", f"/purchase-orders/{p2}/send", role="MANAGER", json={"approve_and_send": True, "version": ver or "zz", "to": "orders@a59-ver.test"})
    assert r.status_code in (409, 400, 422) or _po_status(api, p2) != "DRAFT"
    if r.status_code == 200 and _po_status(api, p2) != "DRAFT" and ver:
        pytest.xfail("ADV59-A11 (low) job A's version string was accepted for job B's purchase order")


# ============================================================ (B) GET /purchase-orders/{id}/prefill

def test_b_prefill_roles_and_money(api, po_limit):
    v = _vendor("pre")
    ref1, p1 = _draft_po(api, vendor=v, approve=True)
    api("patch", f"/purchase-orders/{p1}", role="MANAGER", json={"vendor_email": "orders@a59-pre.test"})
    ref2, p2 = _draft_po(api, vendor=v)
    assert api("get", f"/purchase-orders/{p2}/prefill", role="VIEWER").status_code == 403
    assert api("get", f"/purchase-orders/{p2}/prefill", role=None).status_code == 401
    o = api("get", f"/purchase-orders/{p2}/prefill", role="OPERATOR")
    assert o.status_code == 200 and not _money(o.text) and "last_unit_cost" not in o.text and "last_qty" not in o.text
    m = api("get", f"/purchase-orders/{p2}/prefill", role="MANAGER").json()
    assert m["vendor_email"] == "orders@a59-pre.test" and m["email_source"].startswith("last_used_for_vendor")


def test_b_prefill_never_shows_another_vendors_email_or_prices(api, po_limit):
    va, vb = _vendor("A"), _vendor("B")
    _, pa = _draft_po(api, vendor=va, approve=True, cost="7771.77")
    api("patch", f"/purchase-orders/{pa}", role="MANAGER", json={"vendor_email": "secret@a59-vendor-a.test"})
    _, pb = _draft_po(api, vendor=vb, cost="1.11")
    t = api("get", f"/purchase-orders/{pb}/prefill", role="MANAGER").text
    assert "a59-vendor-a" not in t and "7771" not in t


@pytest.mark.parametrize("name_b", ["{a}", "{a} ", "{a}.", "{a} 2", "{a}x"])
def test_b_a_similar_vendor_name_does_not_borrow_the_remembered_address(api, po_limit, name_b):
    va = _vendor("sim")
    _, pa = _draft_po(api, vendor=va, approve=True, cost="7772.77")
    api("patch", f"/purchase-orders/{pa}", role="MANAGER", json={"vendor_email": "secret@a59-sim.test"})
    vb = name_b.format(a=va)
    if vb.strip() == va:
        return
    _, pb = _draft_po(api, vendor=vb, cost="2.22")
    t = api("get", f"/purchase-orders/{pb}/prefill", role="MANAGER").text
    if "a59-sim" in t or "7772" in t:
        pytest.xfail(f"ADV59-B1 (medium) vendor {vb!r} was given the remembered address/price of {va!r}")


def test_b_a_cancelled_po_is_not_remembered(api, po_limit):
    v = _vendor("canc")
    _, p1 = _draft_po(api, vendor=v)
    api("patch", f"/purchase-orders/{p1}", role="MANAGER", json={"vendor_email": "old@a59-canc.test"})
    assert api("post", f"/purchase-orders/{p1}/cancel", role="MANAGER", json={"reason": "Wrong vendor chosen"}).status_code == 200
    _, p2 = _draft_po(api, vendor=v)
    t = api("get", f"/purchase-orders/{p2}/prefill", role="MANAGER").text
    if "a59-canc" in t:
        pytest.xfail("ADV59-B2 (low) the address of a CANCELLED purchase order was offered as remembered")


@pytest.mark.parametrize("pid", ["999999999", "0", "-5", "abc", "1e3", "9" * 30])
def test_b_odd_ids(api, pid):
    r = api("get", f"/purchase-orders/{pid}/prefill", role="MANAGER")
    assert r.status_code in (400, 404, 422), (pid, r.status_code)


def test_b_prefill_saves_nothing(api, po_limit):
    v = _vendor("nosave")
    _, pid = _draft_po(api, vendor=v)
    before = (_po_row(pid), len(_audit("PO_VENDOR_EMAIL_SET")), len(_audit("VENDOR_ADDED_TO_LIST")))
    for _ in range(3):
        api("get", f"/purchase-orders/{pid}/prefill", role="MANAGER")
    assert before == (_po_row(pid), len(_audit("PO_VENDOR_EMAIL_SET")), len(_audit("VENDOR_ADDED_TO_LIST")))


# ============================================================ (C) Today approval:po rows

def _approval_row(api, pid, role="MANAGER"):
    day = api("get", "/my-day", role=role).json()
    return next((r for r in day["items"] if r["id"] == f"approval:po:{pid}"), None)


def test_c_the_row_is_for_managers_and_admins_only_and_carries_no_money_elsewhere(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    v = _vendor("row")
    _, pid = _draft_po(api, vendor=v)
    assert _approval_row(api, pid, "MANAGER") is not None and _approval_row(api, pid, "ADMIN") is not None
    for role in ("OPERATOR", "VIEWER"):
        t = api("get", "/my-day", role=role).text
        assert f"approval:po:{pid}" not in t and not _money(t) and v not in t, role
    t = api("get", "/me/counts", role="OPERATOR").text + api("get", "/chase", role="OPERATOR").text
    assert not _money(t)


def test_c_confirm_needed_is_right_for_no_price_no_email_gate_and_threshold(api, po_limit, monkeypatch):
    from app.services import today_cache

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    v = _vendor("conf")
    _, pid = _draft_po(api, vendor=v)
    r = _approval_row(api, pid)
    assert r["confirm_needed"]["required"] is True and "email" in (r["confirm_needed"]["why"] or "").lower()
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59-conf.test"})
    today_cache.mark_dirty()
    r = _approval_row(api, pid)
    assert r["email"] == "orders@a59-conf.test" and r["confirm_needed"] == {"required": False, "why": None}, r
    amount = float(r["amount"])
    for above, want in ((amount, False), (amount - 0.01, True), (amount + 0.01, False), (0.0, False)):
        monkeypatch.setattr(settings, "APPROVE_CONFIRM_ABOVE", above)
        today_cache.mark_dirty()
        got = _approval_row(api, pid)["confirm_needed"]["required"]
        if got != want:
            pytest.xfail(f"ADV59-C1 (low) APPROVE_CONFIRM_ABOVE={above} with amount {amount}: confirm_needed.required={got}, expected {want}")
    monkeypatch.setattr(settings, "APPROVE_CONFIRM_ABOVE", 0.0)
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    today_cache.mark_dirty()
    r = _approval_row(api, pid)
    assert r is None or (r["confirm_needed"]["required"] is True and "customer" in r["confirm_needed"]["why"].lower()), r      # with the gate on the row is hidden until the customer's PO is in


def test_c_a_po_with_a_zero_or_missing_price_asks_first(api, po_limit, monkeypatch):
    from app.services import today_cache

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("zero"), cost=0)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59-zero.test"})
    today_cache.mark_dirty()
    r = _approval_row(api, pid)
    if r is not None and r["confirm_needed"]["required"] is not True:
        pytest.xfail("ADV59-C2 (medium) a purchase order whose line has a zero price does not ask first")


def test_c_the_row_goes_after_approve_and_after_cancel_at_once(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    _, p1 = _draft_po(api, vendor=_vendor("gone1"))
    _, p2 = _draft_po(api, vendor=_vendor("gone2"))
    assert _approval_row(api, p1) and _approval_row(api, p2)
    assert api("post", f"/purchase-orders/{p1}/approve", role="MANAGER").status_code == 200
    assert api("post", f"/purchase-orders/{p2}/cancel", role="MANAGER", json={"reason": "Not needed after all"}).status_code == 200
    bad = [n for n, p in (("approved", p1), ("cancelled", p2)) if _approval_row(api, p) is not None]
    if bad:
        pytest.xfail(f"ADV59-C3 (medium) the Approve PO row is still on Today right after the PO was {bad}")


def test_c_an_address_change_shows_on_the_row_at_once(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    _, pid = _draft_po(api, vendor=_vendor("fresh"))
    assert _approval_row(api, pid)["email"] is None
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59-fresh.test"})
    r = _approval_row(api, pid)
    if r["email"] != "orders@a59-fresh.test":
        pytest.xfail("ADV59-C4 (low) the Approve PO row shows a stale address after the PO's address was set")


def test_c_the_row_never_shows_another_vendors_address(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    va, vb = _vendor("ra"), _vendor("rb")
    _, pa = _draft_po(api, vendor=va, approve=True)
    api("patch", f"/purchase-orders/{pa}", role="MANAGER", json={"vendor_email": "only-a@a59-ra.test"})
    _, pb = _draft_po(api, vendor=vb)
    r = _approval_row(api, pb)
    assert "a59-ra" not in json.dumps(r)


# ============================================================ (D) sales-order prefill and catalog search

def _job(api, customer=CUSTOMER):
    rfq = api("post", "/rfqs", json={"customer": customer, "subject": f"A59 {uuid.uuid4().hex[:5]}", "items": [{"description": "screen", "quantity": 2}]}).json()
    return api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]


def test_d_so_prefill_is_managers_only_and_saves_nothing(api):
    ref = _job(api)
    for role, code in (("VIEWER", 403), ("OPERATOR", 403), (None, 401)):
        assert api("get", f"/jobs/{ref}/sales-order/prefill", role=role).status_code == code
    with SessionLocal() as db:
        before = (db.query(OrderDB).count(), db.query(JobDocumentDB).count(), db.query(AuditLogDB).filter(AuditLogDB.action != "LOGIN").count())
    r = api("get", f"/jobs/{ref}/sales-order/prefill", role="MANAGER")
    assert r.status_code == 200, r.text[:300]
    with SessionLocal() as db:
        after = (db.query(OrderDB).count(), db.query(JobDocumentDB).count(), db.query(AuditLogDB).filter(AuditLogDB.action != "LOGIN").count())
    assert before[:2] == after[:2]


def test_d_so_prefill_never_borrows_another_customers_last_order(api):
    from datetime import datetime, timezone

    other = f"A59 Other Customer {uuid.uuid4().hex[:5]} Inc"
    with SessionLocal() as db:
        try:
            db.add(OrderDB(order_id=f"A59{uuid.uuid4().hex[:8]}", customer_po_number="X1", sales_order_number=f"SO-A59-{uuid.uuid4().hex[:5]}", customer_id="A59", customer_name=other, shipping_address="9 Secret Way, Hidden Town",
                           payment_terms="Net 99", line_items=[{"description": "SECRETPART qqq", "quantity": 3, "unit_price": 7777.77}]))
            db.commit()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"cannot build a test order row: {type(exc).__name__}")
    for cust in (CUSTOMER, other.upper(), other + " ", other.replace("Inc", "Incorporated"), other.split()[0] + " " + other.split()[1]):
        ref = _job(api, cust)
        t = api("get", f"/jobs/{ref}/sales-order/prefill", role="MANAGER").text
        if cust in (CUSTOMER, other.split()[0] + " " + other.split()[1]) and ("Secret Way" in t or "7777" in t or "SECRETPART" in t or "Net 99" in t):
            pytest.xfail(f"ADV59-D1 (high) the sales-order prefill for customer {cust!r} carried another customer's last order")


@pytest.mark.parametrize("job", ["JOB-9999-9999", "../etc", "%00", "x" * 300, "JOB-2026-0001'; DROP TABLE jobs;--", "١", " ", "0", "-1", "JOB 1", "null", "%2e%2e"])
def test_d_so_prefill_odd_job_refs(api, job):
    r = api("get", f"/jobs/{job}/sales-order/prefill", role="MANAGER")
    if job == "\u0661" and r.status_code == 200:
        pytest.xfail("ADV59-D3 (low) a job reference written in Arabic-Indic digits ('\u0661') resolves to job number 1 (int() accepts any Unicode digit)")
    assert r.status_code in (400, 404, 405, 422), (job[:30], r.status_code)


@pytest.mark.parametrize("q", ["OC755507", "oc755507", " OC755507 ", "Hammermill screen", "OC7555", "OC75550", ".*", "(", "[", "\\", "%", "_", "a" * 100, "'; DROP", "\u0000", "​OC755507", "OC755507\n"])
def test_d_catalog_search_exact_first_never_leaks_cost_or_vendor_and_never_500(api, q):
    r = api("get", "/catalog/items", role="VIEWER", params={"q": q, "limit": 25})
    assert r.status_code in (200, 422), (q[:20], r.status_code, r.text[:150])
    if r.status_code != 200:
        return
    t = r.text
    assert not [w for w in ("NIBROCK", "ZIBO", "1785", "standard_cost", "preferred_vendor", "base_price") if w in t], t[:200]
    rows = r.json()
    assert all(set(x) <= {"item_id", "description", "exact"} for x in rows)
    if q.strip() == "OC755507" or q == "oc755507":
        assert rows[0]["item_id"] == "OC755507" and rows[0]["exact"] is True


@pytest.mark.parametrize("q,partial", [("OC75550", True), ("OC7555", True), ("OC75", True), ("Hammermil", True), ("Hammermill scree", True)])
def test_d_a_partial_text_is_not_flagged_exact(api, q, partial):
    rows = api("get", "/catalog/items", role="VIEWER", params={"q": q, "limit": 5}).json()
    if rows and rows[0]["exact"]:
        pytest.xfail(f"ADV59-D2 (medium) the partial text {q!r} is flagged exact ({rows[0]['item_id']}): the sales-order dialog would pick that part by itself")


@pytest.mark.parametrize("limit", [0, 26, -1, "x", "", 1e9])
def test_d_catalog_limit_bounds(api, limit):
    r = api("get", "/catalog/items", role="VIEWER", params={"q": "OC", "limit": limit})
    assert r.status_code in (200, 422) and r.status_code != 500
    if r.status_code == 200:
        assert len(r.json()) <= 25


def test_d_catalog_long_query_and_no_auth(api):
    assert api("get", "/catalog/items", role="VIEWER", params={"q": "a" * 101}).status_code == 422
    assert api("get", "/catalog/items", role=None, params={"q": "OC"}).status_code == 401
