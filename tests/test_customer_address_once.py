"""A customer's address saved on one request is reused for the next one of the same company: take-and-reply and reply-draft never ask twice, and say where it came from. Temp DB, nothing sent."""
import uuid

from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _rfq(api, customer, contact=None):
    body = {"customer": customer, "subject": f"Once {uuid.uuid4().hex[:5]}", "items": [{"description": "plate", "quantity": 2}]}
    if contact:
        body["contact_email"] = contact
    return api("post", "/rfqs", json=body).json()


def _answered(rfq):
    """Someone at Allied has replied to this request (so its address is a confirmed one)."""
    from datetime import datetime, timezone

    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        db.get(RfqDB, rfq["id"]).acknowledged_at = datetime.now(timezone.utc)
        db.commit()


def test_take_and_reply_reuses_the_address_saved_on_another_request_of_the_same_customer(api):
    cust = f"Once Customer {uuid.uuid4().hex[:6]} Inc"
    first = _rfq(api, cust, f"buyer{uuid.uuid4().hex[:4]}@once-customer.test")
    _answered(first)
    second = _rfq(api, cust)
    assert not second.get("contact_email")
    r = api("post", f"/rfqs/{second['id']}/take-and-reply", role="OPERATOR")
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["drafted"] is True and not j.get("needs_address")
    assert j["email_source"].startswith("another_request_of_this_customer") and first["number"] in j["email_source"]
    assert j["to"][0].endswith("@once-customer.test")


def test_a_customer_with_no_saved_address_is_still_asked_once(api):
    r = api("post", f"/rfqs/{_rfq(api, f'Nobody {uuid.uuid4().hex[:6]} Ltd')['id']}/take-and-reply", role="OPERATOR")
    assert r.status_code == 200 and r.json().get("needs_address") is True


def test_reply_draft_for_a_request_reuses_the_saved_address_and_says_so(api):
    cust = f"Once Reply {uuid.uuid4().hex[:6]} Inc"
    _answered(_rfq(api, cust, f"buyer{uuid.uuid4().hex[:4]}@once-reply.test"))
    second = _rfq(api, cust)
    r = api("post", "/ai/reply-draft", role="OPERATOR", json={"source": "rfq", "id": second["number"]})
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["drafted"] is True and str(j["email_source"]).startswith("another_request_of_this_customer") and "once-reply.test" in j["to"]


def test_a_vendors_address_on_another_request_is_never_reused(api):
    from app.services import contact_book

    vend = sorted(a for a in contact_book.vendor_addresses())
    if not vend:
        return
    cust = f"Once Vendorish {uuid.uuid4().hex[:6]} Inc"
    _rfq(api, cust, vend[0])
    second = _rfq(api, cust)
    r = api("post", f"/rfqs/{second['id']}/take-and-reply", role="OPERATOR")
    assert r.status_code == 200 and r.json().get("needs_address") is True


def test_taking_a_request_resolves_its_new_and_overdue_alerts(api):
    from app.services.coordination import notify

    cust = f"Alert Co {uuid.uuid4().hex[:6]}"
    r = _rfq(api, cust, "buyer@alert-co.test")
    notify.notify("rfq_overdue", f"rfq-overdue:{r['id']}:2026-12-01", f"Quote overdue: {r['number']}", "late", severity="warning", to=["boss@allied.test"], link=f"/rfqs?id={r['id']}")
    assert any(f"rfq-overdue:{r['id']}:" in str(n.get("dedup_key", "")) or r["number"] in n["title"] for n in notify.inbox("boss@allied.test", open_only=True, limit=200))
    assert api("post", f"/rfqs/{r['id']}/take-and-reply", role="OPERATOR").status_code == 200
    assert not any(r["number"] in n["title"] and n["title"].startswith("Quote overdue") for n in notify.inbox("boss@allied.test", open_only=True, limit=200))


def test_the_new_request_row_says_up_front_whether_an_address_is_needed(api):
    from app.services import my_day

    cust = f"Row Co {uuid.uuid4().hex[:6]}"
    first = _rfq(api, cust, "buyer@row-co.test")
    _answered(first)
    api("patch", f"/rfqs/{first['id']}", role="OPERATOR", json={"owner_email": api.email("OPERATOR")})
    second = _rfq(api, cust)
    lonely = _rfq(api, f"Lonely {uuid.uuid4().hex[:6]} Ltd")
    rows = {r["id"]: r for r in my_day.items({"email": api.email("OPERATOR"), "role": "OPERATOR"})["items"] if r["kind"] == "rfq"}
    a, b = rows[f"rfq:{second['id']}"], rows[f"rfq:{lonely['id']}"]
    assert a["needs_address"] is False and a["address_hint"]["email"] == "buyer@row-co.test" and a["address_hint"]["email_source"].startswith("another_request")
    assert b["needs_address"] is True and b["address_hint"] is None


def test_an_unanswered_inbound_address_is_only_a_suggestion_never_the_address_used(api):
    cust = f"Stranger Co {uuid.uuid4().hex[:6]} Inc"
    _rfq(api, cust, "someone@stranger-copy.test")                                   # nobody at Allied has answered it
    second = _rfq(api, cust)
    j = api("post", f"/rfqs/{second['id']}/take-and-reply", role="OPERATOR").json()
    assert j["drafted"] is False and j["needs_address"] is True and j["address_suggestion"]["email"] == "someone@stranger-copy.test"
    assert j["address_suggestion"]["email_source"].startswith("unconfirmed_request")


def test_reuse_refuses_vendor_domains_allied_addresses_accounts_free_mail_and_lost_requests(api, monkeypatch):
    from app.services import contact_book

    vend = "sales@nibrockinc.com"
    monkeypatch.setattr(contact_book, "vendor_addresses", lambda: {vend})
    cases = [("orders@nibrockinc.com", "vendor's other mailbox"), ("x@mail.nibrockinc.com", "subdomain of a vendor"), ("x@alliedweldingsystems.com", "Allied"),
             ("x@ops.alliedweldingsystems.com", "Allied subdomain"), ("accounts.payable@buyer-co.test", "accounts"), ("buyer@gmail.com", "free mail from a request")]
    for addr, why in cases:
        cust = f"Refuse Co {uuid.uuid4().hex[:6]} Inc"
        _answered(_rfq(api, cust, addr))
        got = contact_book.saved_customer_address(cust, None)
        assert not got.get("email"), why
    lost = f"Lost Co {uuid.uuid4().hex[:6]} Inc"
    r = _rfq(api, lost, "buyer@lost-co.test")
    _answered(r)
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        db.get(RfqDB, r["id"]).status = "LOST"
        db.commit()
    assert not contact_book.saved_customer_address(lost, None).get("email")


def test_a_suggestion_only_comes_from_a_live_status(api):
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    for status, expect in (("NEW", True), ("SPAM", False), ("CLOSED", False), ("WEIRD", False), ("LOST", False)):
        cust = f"Status Co {uuid.uuid4().hex[:6]} Inc"
        r = _rfq(api, cust, "someone@status-co.test")
        with SessionLocal() as db:
            db.get(RfqDB, r["id"]).status = status
            db.commit()
        from app.services import contact_book

        assert bool(contact_book.saved_customer_address(cust, None).get("suggestion")) is expect, status
