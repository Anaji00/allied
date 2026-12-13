"""One-click PO: approve_and_send in ONE call (same gates) and the prefill of remembered vendor email and last price. Temp DB, fakes only; nothing is sent."""
import uuid

from tests.test_adversary_round55 import CN_VENDOR, COST, CUSTOMER, TAG, api, client, po_limit, _po_status  # noqa: F401


def _draft_po(api, vendor=CN_VENDOR, cost=COST, qty=2, approve=False):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"One {TAG}-{uuid.uuid4().hex[:4]}", "items": [{"description": "hose", "quantity": qty}]}).json()
    job = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()
    api("post", f"/jobs/{job['ref']}/design/approve", role="MANAGER")
    po = api("post", f"/jobs/{job['ref']}/purchase-orders", json={"vendor": vendor, "lines": [{"description": "5in flex hose", "quantity": qty, "unit_cost": cost, "revision": "A"}]}).json()
    if approve:
        assert api("post", f"/purchase-orders/{po['id']}/approve", role="ADMIN").status_code == 200
    return job["ref"], po["id"]


def test_approve_and_send_is_one_call_with_the_outcome_and_the_facts(api, po_limit):
    ref, pid = _draft_po(api)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code == 200, r.text[:400]
    j = r.json()
    assert j["outcome"] in ("sent", "sending", "queued_email_off", "not_sent") and set(j["facts"]) == {"vendor", "to", "subject", "attachments", "po_number"}
    assert j["facts"]["po_number"] and j["po"]["approved_by"]
    if j["outcome"] in ("queued_email_off", "not_sent"):
        assert j["sent"] is False and _po_status(api, pid) == "APPROVED"


def test_an_operator_cannot_approve_and_send(api, po_limit):
    ref, pid = _draft_po(api)
    r = api("post", f"/purchase-orders/{pid}/send", role="OPERATOR", json={"approve_and_send": True})
    assert r.status_code == 403 and _po_status(api, pid) == "DRAFT"


def test_the_gates_still_hold_in_one_call(api, po_limit, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    ref, pid = _draft_po(api)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code in (400, 422) and _po_status(api, pid) == "DRAFT"               # no customer PO yet: refused, nothing sent
    bad = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "override_reason": ["x"]})
    assert bad.status_code == 400
    ok = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "override_reason": "Customer confirmed by phone"})
    assert ok.status_code == 200, ok.text[:300]


def test_prefill_remembers_the_vendor_email_and_the_last_price_for_a_manager_only(api, po_limit):
    ref1, p1 = _draft_po(api, approve=True)
    api("patch", f"/purchase-orders/{p1}", role="MANAGER", json={"vendor_email": "orders@remembered-vendor.test"})
    ref2, p2 = _draft_po(api, cost=COST)                                                          # a later job, same vendor and item
    api("patch", f"/purchase-orders/{p2}", role="MANAGER", json={"vendor_email": ""})
    m = api("get", f"/purchase-orders/{p2}/prefill", role="MANAGER")
    assert m.status_code == 200, m.text[:300]
    j = m.json()
    assert j["vendor"] and j["lines"][0]["last_po"] and "last_unit_cost" in j["lines"][0] and j["vendor_email"]
    o = api("get", f"/purchase-orders/{p2}/prefill", role="OPERATOR").json()
    assert "last_unit_cost" not in o["lines"][0] and o["lines"][0]["last_po"]


def test_the_address_is_typed_once_saved_to_the_vendor_list_and_used_in_one_call(api, po_limit):
    from app.services import master_vendors

    name = f"Typed Once Vendor {uuid.uuid4().hex[:5]}"
    ref, pid = _draft_po(api, vendor=name)
    assert not master_vendors.email_for(name)
    bad = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "buyer@alliedweldingsystems.com"})
    assert bad.status_code in (400, 422) and _po_status(api, pid) == "DRAFT"                       # Allied's own address: refused, nothing saved
    assert api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": ["x@y.test"]}).status_code in (400, 422)
    assert api("post", f"/purchase-orders/{pid}/send", role="OPERATOR", json={"approve_and_send": True, "to": "ops@typed-once.test"}).status_code == 403
    ok = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "ops@typed-once.test"})
    assert ok.status_code == 200, ok.text[:400]
    j = ok.json()
    assert j["facts"]["to"] == "ops@typed-once.test" and j["outcome"] in ("sent", "sending", "queued_email_off", "not_sent")
    assert master_vendors.email_for(name) == "ops@typed-once.test"
    pre = api("get", f"/purchase-orders/{pid}/prefill", role="MANAGER").json()
    assert pre["vendor_id"] and pre["vendor_email"] == "ops@typed-once.test"


def _rfq_contact_job(api, email):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Addr {TAG}-{uuid.uuid4().hex[:4]}", "contact_email": email, "items": [{"description": "hose", "quantity": 1}]}).json()
    return rfq


import pytest  # noqa: E402


@pytest.mark.parametrize("gate", [True, False])
@pytest.mark.parametrize("kind", ["customer_rfq_contact", "customer_colleague_same_domain", "allied", "allied_sub", "accounts", "billing", "customer_domain_by_name", "other_vendor"])
def test_a_wrong_address_is_refused_before_anything_in_either_gate_order(api, po_limit, monkeypatch, gate, kind):
    from app.config import settings
    from app.services import master_vendors

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", gate)
    name = f"Refuse Vendor {uuid.uuid4().hex[:5]}"
    ref, pid = _draft_po(api, vendor=name)
    tag = uuid.uuid4().hex[:6]
    cust = f"buyer@cust-{tag}.example.test"
    _rfq_contact_job(api, cust)
    bad = {"customer_rfq_contact": cust, "customer_colleague_same_domain": f"other@cust-{tag}.example.test", "allied": "orders@alliedweldingsystems.com", "allied_sub": "x@mail.alliedweldingsystems.com",
           "accounts": f"accounts@vendor-{tag}.test", "billing": f"billing@vendor-{tag}.test", "customer_domain_by_name": "x@owenscorning.example.test", "other_vendor": None}[kind]
    if kind == "other_vendor":
        other = f"Other Vendor {uuid.uuid4().hex[:5]}"
        _draft_po(api, vendor=other)
        api("post", "/vendor-list/add", role="MANAGER", json={"name": other, "email": f"sales@other-{tag}.test"})
        api("post", "/vendor-list/add", role="MANAGER", json={"name": other, "email": f"sales@other-{tag}.test", "confirm": True, "version": __import__("app.services.vendor_list_add", fromlist=["x"])._version(other, f"sales@other-{tag}.test")})
        bad = f"sales@other-{tag}.test"
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": bad})
    assert r.status_code in (400, 422), (kind, gate, r.status_code, r.text[:200])
    assert _po_status(api, pid) == "DRAFT" and not master_vendors.email_for(name)                    # nothing approved, nothing saved


def test_a_good_address_refused_later_by_the_customer_po_gate_saves_nothing(api, po_limit, monkeypatch):
    from app.config import settings
    from app.services import master_vendors

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True)
    name = f"Gate Vendor {uuid.uuid4().hex[:5]}"
    ref, pid = _draft_po(api, vendor=name)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "ops@gate-vendor.test"})
    assert r.status_code in (400, 422), r.text[:200]
    assert _po_status(api, pid) == "DRAFT" and not master_vendors.email_for(name)
    assert not api("get", f"/purchase-orders/{pid}", role="MANAGER").json()["vendor_email"] or api("get", f"/purchase-orders/{pid}", role="MANAGER").json()["vendor_email"] != "ops@gate-vendor.test"


def test_no_to_uses_the_remembered_address_and_a_listed_one_sends_there(api, po_limit, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    name = f"Remember Vendor {uuid.uuid4().hex[:5]}"
    ref1, p1 = _draft_po(api, vendor=name)
    api("patch", f"/purchase-orders/{p1}", role="MANAGER", json={"vendor_email": "orders@remember-vendor.test"})
    ref2, p2 = _draft_po(api, vendor=name)
    api("patch", f"/purchase-orders/{p2}", role="MANAGER", json={"vendor_email": ""})
    r = api("post", f"/purchase-orders/{p2}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code == 200, r.text[:300]
    assert r.json()["facts"]["to"] == "orders@remember-vendor.test" and r.json()["outcome"] in ("sent", "sending", "queued_email_off", "not_sent")


def test_no_email_anywhere_leaves_the_po_draft(api, po_limit, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=f"Nowhere Vendor {uuid.uuid4().hex[:5]}")
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": ""})
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code in (400, 422) and "No email on file" in r.text and _po_status(api, pid) == "DRAFT"


def test_a_guard_refusal_leaves_the_po_draft(api, po_limit, monkeypatch):
    from app.config import settings
    from app.services import outbound_guard

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=f"Guard Vendor {uuid.uuid4().hex[:5]}")
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@guard-vendor.test"})

    def refuse(*a, **k):
        raise ValueError("The email would name the customer.")
    monkeypatch.setattr(outbound_guard, "enforce_po", refuse)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code in (400, 422) and _po_status(api, pid) == "DRAFT"


def test_a_failed_send_after_approval_is_told_plainly_stays_visible_on_today_and_is_retryable(api, po_limit, monkeypatch):
    from app.config import settings
    from app.services.assistant import agent

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=f"Fail Vendor {uuid.uuid4().hex[:5]}")
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@fail-vendor.test"})
    real = agent.decide

    def boom(*a, **k):
        raise ValueError("The mail server refused the message.")
    monkeypatch.setattr(agent, "decide", boom)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["outcome"] == "not_sent" and j["sent"] is False and j["status"] == "APPROVED" and j["message"].startswith("Approved but not sent:") and j["retry"]["body"] == {"approve_and_send": True}
    from app.services import today_cache

    today_cache.mark_dirty()
    day = api("get", "/my-day", role="MANAGER").json()
    row = next(x for x in day["items"] if x["id"] == f"approval:po-send:{pid}")
    assert row["approved_not_sent"] is True and "Approved, not sent" in row["sentence"] and row["primary_action"]["body"] == {"approve_and_send": True}
    monkeypatch.setattr(agent, "decide", real)                                       # the retry goes through the normal path
    again = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert again.status_code == 200 and again.json()["outcome"] in ("sent", "sending", "queued_email_off", "not_sent")


def test_a_cancelled_po_saves_nothing_and_a_replay_gives_the_same_answer_with_one_audit_row(api, po_limit, monkeypatch):
    from app.config import settings
    from app.core.database import SessionLocal
    from app.models.db_models import AuditLogDB

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    name = f"Replay Vendor {uuid.uuid4().hex[:5]}"
    ref, pid = _draft_po(api, vendor=name)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": ""})
    assert api("post", f"/purchase-orders/{pid}/cancel", role="MANAGER", json={"reason": "test"}).status_code in (200, 204)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@replay-vendor.test"})
    assert r.status_code == 400 and "cancelled" in r.text.lower()
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "PO_VENDOR_EMAIL_SET", AuditLogDB.resource_id == str(pid)).count() == 0
    ref2, p2 = _draft_po(api, vendor=name)
    first = api("post", f"/purchase-orders/{p2}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@replay-vendor.test"})
    again = api("post", f"/purchase-orders/{p2}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@replay-vendor.test"})
    assert first.status_code == 200 and again.status_code == 200
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "PO_VENDOR_EMAIL_SET", AuditLogDB.resource_id == str(p2)).count() == 1


def test_punycode_domains_are_refused(api, po_limit, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    ref, pid = _draft_po(api, vendor=f"Puny Vendor {uuid.uuid4().hex[:5]}")
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True, "to": "orders@xn--80ak6aa92e.test"})
    assert r.status_code == 400 and "punycode" in r.text.lower() and _po_status(api, pid) == "DRAFT"


def test_a_part_prefix_is_a_candidate_never_exact_and_non_ascii_digits_are_not_a_job():
    from app.services.coordination import jobs
    from app.core.container import get_entity_matcher

    ids = [i for i in get_entity_matcher().items_cache.keys() if len(str(i)) >= 6]
    if ids:
        iid = str(ids[0])
        got = jobs.catalog_search(iid[:-1], 5)
        assert all(not g["exact"] for g in got if str(g["item_id"]).casefold() != iid[:-1].casefold())
        assert jobs.catalog_search(iid.lower(), 5)[0]["exact"] is True
    import pytest

    with pytest.raises(LookupError):
        jobs.get("١")


def test_a_failed_send_after_approval_is_logged_without_addresses_or_prices(api, po_limit, monkeypatch, caplog):
    import logging

    from app.config import settings
    from app.services.assistant import agent

    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    name = f"Log Vendor {uuid.uuid4().hex[:5]}"
    ref, pid = _draft_po(api, vendor=name)
    api("patch", f"/purchase-orders/{pid}", role="MANAGER", json={"vendor_email": "orders@log-vendor.test"})
    monkeypatch.setattr(agent, "decide", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down for orders@log-vendor.test price 1234.56")))
    with caplog.at_level(logging.ERROR):
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"approve_and_send": True})
    assert r.json()["outcome"] == "not_sent"
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert f"purchase order id {pid}" in text and name in text and "RuntimeError" in text
    assert "@" not in text.split("Approved but not sent")[-1] and "1234" not in text and "log-vendor.test" not in text
