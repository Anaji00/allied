"""Round 59d (adversary): every failure point of POST /purchase-orders/{id}/send {approve_and_send} must leave the PO DRAFT (refused before approving) or APPROVED with a clear not_sent outcome that is
visible and retryable; never approved-and-invisible; no duplicate numbers/audit/drafts on retry; concurrency on retry. Temp DB and fakes only; nothing is sent."""
import json
import threading
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB
from tests.test_adversary_round55 import CUSTOMER, TAG, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59 import _audit, _draft_po, _listed, _pending, _po_row, _po_status, _vendor, _tidy  # noqa: F401

OUTCOMES_OK = ("not_sent", "queued_email_off", "sent", "sending")


def _send(api, pid, **body):
    return api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, **body})


def _row_visible(api, pid):
    t = json.dumps(api("get", "/my-day", role="MANAGER").json())
    return f"po:{pid}" in t or f"ref={pid}" in t or f'"po_id": {pid}' in t


def _judge(api, pid, r, label, retry=True):
    """None when fine, else a sentence."""
    st = _po_status(api, pid)
    if r.status_code == 500:
        return f"{label}: 500 and the PO is {st}" if st != "DRAFT" else None
    if st == "DRAFT":
        return None if r.status_code in (400, 403, 404, 409, 422) or r.status_code == 200 and r.json().get("outcome") else f"{label}: DRAFT but answer {r.status_code}"
    if st in ("APPROVED",):
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code == 200 and j.get("outcome") in OUTCOMES_OK:
            return None
        msg = json.dumps(j)[:140]
        return f"{label}: PO left APPROVED but the answer was {r.status_code} {msg} (invisible / not a not_sent outcome)"
    return None


def _count_audit(prefix=""):
    with SessionLocal() as db:
        return db.query(AuditLogDB).filter(AuditLogDB.action != "LOGIN").count()


def test_a_no_email_anywhere_refuses_before_approving(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("noemail"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": ""})
    r = _send(api, pid)
    bad = _judge(api, pid, r, "no email anywhere")
    if bad or _po_status(api, pid) != "DRAFT":
        pytest.xfail(f"ADV59D-1 (high) {bad or 'no email anywhere: the PO was approved although it can not be sent (should stay DRAFT)'}")


def test_b_an_email_only_on_the_vendor_list_is_used_without_to(api, po_limit, monkeypatch):
    from app.services import vendor_list_add

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    v = _vendor("listonly")
    assert api("post", "/vendor-list/add", role="MANAGER", json={"name": v, "email": "orders@a59d-list.test", "confirm": True, "version": vendor_list_add._version(v, "orders@a59d-list.test")}).status_code in (200, 201)
    ref, pid = _draft_po(api, vendor=v)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": ""})
    r = _send(api, pid)
    bad = _judge(api, pid, r, "list-only email, no `to`")
    if r.status_code != 200 or bad:
        pytest.xfail(f"ADV59D-2 (high) vendor email only on the vendor list, no `to`: {r.status_code} {r.text[:120]}; {bad or ''} (PO is {_po_status(api, pid)})")


@pytest.mark.parametrize("file_ids", [[999999999], [-1], ["x"], "abc", [None], [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]], ids=["missing", "negative", "text", "notlist", "none", "many"])
def test_c_a_missing_or_odd_attachment_fails_without_leaving_an_invisible_approval(api, po_limit, monkeypatch, file_ids):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("att"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-att.test"})
    r = _send(api, pid, file_ids=file_ids)
    bad = _judge(api, pid, r, f"file_ids={str(file_ids)[:20]}")
    if bad:
        pytest.xfail(f"ADV59D-3 (high) {bad}")


def test_d_a_guard_refusal_on_the_address_leaves_draft_or_a_visible_not_sent(api, po_limit, monkeypatch):
    from app.services import contact_book

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    cust = sorted(contact_book.customer_addresses())
    bad_to = ["someone@alliedweldingsystems.com"] + cust[:1]
    problems = []
    for to in bad_to:
        ref, pid = _draft_po(api, vendor=_vendor("guard"))
        api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": to})            # an unsafe address already on the PO (typed by an operator earlier)
        r = _send(api, pid)
        if r.status_code == 200 and r.json().get("sent"):
            problems.append(f"{to}: SENT to an unsafe address")
        j = _judge(api, pid, r, f"unsafe address on the PO ({to})")
        if j:
            problems.append(j)
    if problems:
        pytest.xfail(f"ADV59D-4 (high) {problems}")


def test_e_email_off_is_approved_not_sent_visible_and_retry_is_clean(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    v = _vendor("off")
    ref, pid = _draft_po(api, vendor=v)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-off.test"})
    r = _send(api, pid)
    assert r.status_code == 200, r.text[:200]
    j = r.json()
    if j["outcome"] in ("queued_email_off", "not_sent"):
        assert j["sent"] is False and _po_status(api, pid) == "APPROVED"
    num, audit0, pend0 = _po_row(pid)["po_number"], _count_audit(), len(_pending(pid))
    for _ in range(3):
        r2 = _send(api, pid)
        assert r2.status_code in (200, 400, 409), r2.text[:200]
        if r2.status_code != 200 and "already" in r2.text.lower() and _po_status(api, pid) == "APPROVED":
            pytest.xfail(f"ADV59D-5 (medium) retrying an approved, not-sent PO answers an error instead of retrying: {r2.status_code} {r2.text[:100]}")
    probs = []
    if _po_row(pid)["po_number"] != num:
        probs.append("PO number changed")
    if len(_pending(pid)) > max(pend0, 1):
        probs.append(f"duplicate drafts {len(_pending(pid))}")
    if _count_audit() - audit0 > 6:
        probs.append(f"audit +{_count_audit() - audit0} on three retries")
    if probs:
        pytest.xfail(f"ADV59D-6 (medium) retry of an approved not-sent PO: {probs}")


def test_f_a_transport_error_after_approving_is_visible_and_retryable(api, po_limit, monkeypatch):
    from app.services.assistant import agent

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("transport"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-tr.test"})
    real = agent.decide

    def boom(*a, **k):
        raise RuntimeError("smtp transport down")

    monkeypatch.setattr(agent, "decide", boom)
    r = _send(api, pid)
    bad = _judge(api, pid, r, "transport error")
    monkeypatch.setattr(agent, "decide", real)
    retry = _send(api, pid)
    if bad:
        pytest.xfail(f"ADV59D-7 (high) {bad}")
    if retry.status_code >= 400 and _po_status(api, pid) == "APPROVED":
        pytest.xfail(f"ADV59D-8 (high) after a transport error the PO could not be retried: {retry.status_code} {retry.text[:100]}")


@pytest.mark.parametrize("what", ["no_lines", "zero_price", "negative_price"])
def test_g_a_po_without_lines_or_prices_is_refused_before_approving(api, po_limit, monkeypatch, what):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"D59 {uuid.uuid4().hex[:5]}", "items": [{"description": "hose", "quantity": 1}]}).json()
    job = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    api("post", f"/jobs/{job}/design/approve", role="MANAGER")
    lines = [] if what == "no_lines" else [{"description": "hose", "quantity": 1, "unit_cost": 0 if what == "zero_price" else -5, "revision": "A"}]
    po = api("post", f"/jobs/{job}/purchase-orders", json={"vendor": _vendor(what), "lines": lines})
    if po.status_code >= 400:
        return                                                                       # refused when drafted: fine
    pid = po.json()["id"]
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-lines.test"})
    r = _send(api, pid)
    if _po_status(api, pid) != "DRAFT" and what != "zero_price":
        pytest.xfail(f"ADV59D-9 (medium) a PO with {what.replace('_', ' ')} was approved by the one-click call (status {_po_status(api, pid)}, answer {r.status_code})")
    if _po_status(api, pid) != "DRAFT" and what == "zero_price":
        pytest.xfail("ADV59D-10 (low) a PO with a zero-priced line was approved by the one-click call (the Today row asks first, the call does not)")


def test_h_a_cancelled_po_and_a_cancelled_vendor(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("canc"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-canc.test"})
    assert api("post", f"/purchase-orders/{pid}/cancel", role="MANAGER", json={"reason": "Wrong vendor chosen"}).status_code == 200
    r = _send(api, pid)
    assert r.status_code != 500, r.text[:200]
    if _po_status(api, pid) != "CANCELLED" or (r.status_code == 200 and r.json().get("sent")):
        pytest.xfail(f"ADV59D-11 (high) a cancelled PO was revived or sent: status {_po_status(api, pid)}, answer {r.status_code}")


def test_i_concurrent_retries_of_an_approved_not_sent_po_are_clean(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("conc"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-conc.test"})
    assert _send(api, pid).status_code == 200
    num, a0 = _po_row(pid)["po_number"], _count_audit()
    out = []
    ts = [threading.Thread(target=lambda: out.append(_send(api, pid).status_code)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert 500 not in out, out
    probs = []
    if _po_row(pid)["po_number"] != num:
        probs.append("PO number changed")
    if len(_pending(pid)) > 1:
        probs.append(f"{len(_pending(pid))} pending drafts")
    if _count_audit() - a0 > 12:
        probs.append(f"audit +{_count_audit() - a0}")
    if probs:
        pytest.xfail(f"ADV59D-12 (medium) six concurrent retries: {probs}; statuses {sorted(out)}")


def test_j_never_approved_and_invisible_the_today_row_or_a_not_sent_marker_exists(api, po_limit, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=_vendor("vis"))
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@a59d-vis.test"})
    r = _send(api, pid)
    assert r.status_code == 200
    if r.json().get("outcome") in ("queued_email_off", "not_sent"):
        t = json.dumps(api("get", f"/purchase-orders/{pid}", role="MANAGER").json()).lower() + json.dumps(api("get", f"/jobs/{ref}", role="MANAGER").json()).lower()
        if not ("send_queued" in t or "not sent" in t or "queued" in t or "waiting to be sent" in t) and not _row_visible(api, pid):
            pytest.xfail("ADV59D-13 (high) the PO is APPROVED but not sent and nothing on the PO, the job or Today says so")
