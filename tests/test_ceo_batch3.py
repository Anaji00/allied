"""CEO batch 3: a queued-only PO never reads as done; a chase for an unlisted vendor has a runnable action; customer suggestions include request-only names; contacts offer one-button fixes. Temp DB only."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import VendorJobDB
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR", who="b3"):
    return {"Authorization": "Bearer " + staff_token(f"{who}-{role.lower()}@alliedweldingsystems.com", role)}


# ------------------------------------------------------------------ (1) a queued-only PO is "Waiting to send" everywhere

def test_a_queued_only_po_reads_waiting_to_send_everywhere(client, monkeypatch):
    from app.services.outbound_email_service import outbound_email_service
    from tests.test_adversary_po import FakeMail
    from tests.test_po_sent_by_hand import _setup

    fake = FakeMail(status="DRAFTED")
    monkeypatch.setattr(outbound_email_service, "send_purchase_order", fake.send_purchase_order)
    monkeypatch.setattr(outbound_email_service, "status", lambda: {"mode": "DRAFT_ONLY", "redirect_to": None, "detail": "off"}, raising=False)
    ref, po = _setup()
    shown = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json={}, headers=H("MANAGER")).json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/send", json=shown["confirm"]["body"], headers=H("MANAGER"))
    one = client.get(f"/api/v1/purchase-orders/{po['id']}", headers=H("MANAGER")).json()
    assert one["status_word"] == "Waiting to send" and one["send_queued"]
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    assert [p["status_word"] for p in job["purchase_orders"]] == ["Waiting to send"]
    assert "PO_ISSUED" not in job["done"] and job["stage"] != "PO_ISSUED"
    assert "Waiting to send the purchase order" in job["waiting_line"] and any(w.get("kind") == "send_po" for w in job["waiting"])
    rows = [r for r in client.get("/api/v1/purchase-orders", headers=H("MANAGER")).json() if r.get("purchase_order_id") == po["id"]]
    assert rows and rows[0]["status_word"] == "Waiting to send" and rows[0]["next_action"]["label"] == "Waiting to send"
    making = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json().get("making") or []
    assert not making
    # a hand-sent mark makes it done
    done = client.post(f"/api/v1/purchase-orders/{po['id']}/mark-sent", json={"how": "email", "when": None, "note": "sent myself"}, headers=H("MANAGER"))
    assert done.status_code == 200, done.text
    after = client.get(f"/api/v1/purchase-orders/{po['id']}", headers=H("MANAGER")).json()
    assert after["status_word"] != "Waiting to send"


# ------------------------------------------------------------------ (2) a chase for a vendor not on the master list can be fixed from the screen

def _vendor_job(vendor):
    with SessionLocal() as db:
        j = VendorJobDB(vendor=vendor, description="gaskets", po_number=str(uuid.uuid4().int % 10**6), promised_on="2026-11-24", promised_original="2026-11-04", status="IN PRODUCTION")
        db.add(j)
        db.commit()
        return j.id


def test_chase_for_an_unlisted_vendor_has_an_add_action_for_a_manager_and_names_who_for_others(client):
    name = f"Brand New Fab {uuid.uuid4().hex[:4]}"
    jid = _vendor_job(name)
    mgr = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "new_date"}, headers=H("MANAGER")).json()
    assert mgr["needs_address"] and mgr["action"]["path"] == "/api/v1/vendor-list/add" and mgr["action"]["needs_input"] == ["email"] and mgr["ask_a_manager"] is None
    op = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "new_date"}, headers=H("OPERATOR")).json()
    assert op["action"] is None and op["ask_a_manager"]["who"] and "Ask " in op["ask_a_manager"]["text"]
    assert client.post("/api/v1/vendor-list/add", json={"name": name, "email": "x@brand-new.test"}, headers=H("OPERATOR")).status_code == 403
    # preview, then confirm with the version; a changed address needs a fresh look
    prev = client.post("/api/v1/vendor-list/add", json={"name": name, "email": "orders@brand-new.test", "vendor_job_id": jid, "kind": "new_date"}, headers=H("MANAGER")).json()
    assert prev["added"] is False and prev["version"] and prev["confirm"]["body"]["confirm"] is True
    bad = client.post("/api/v1/vendor-list/add", json={**prev["confirm"]["body"], "email": "other@brand-new.test"}, headers=H("MANAGER"))
    assert bad.status_code == 422
    assert client.post("/api/v1/vendor-list/add", json={"name": name, "email": "not an address", "confirm": True, "version": "x"}, headers=H("MANAGER")).status_code == 422
    done = client.post("/api/v1/vendor-list/add", json=prev["confirm"]["body"], headers=H("MANAGER")).json()
    assert done["added"] is True and done["vendor_id"] and done["redraft"]["body"]["vendor_job_id"] == jid
    again = client.post("/api/v1/ai/vendor-reply-draft", json=done["redraft"]["body"], headers=H("MANAGER")).json()
    assert again["drafted"] is True and again["to"] == "orders@brand-new.test"
    assert client.post("/api/v1/vendor-list/add", json={"name": name, "email": "orders@brand-new.test"}, headers=H("MANAGER")).status_code == 422       # already listed with an address


# ------------------------------------------------------------------ (3) customer suggestions include request-only customers; (4) one-button contact fixes

def test_customer_suggest_finds_request_only_customers_and_a_manager_can_promote_one(client, monkeypatch):
    from app.core.container import get_entity_matcher
    from app.services.coordination import rfqs
    from tests.test_adversary_po import BOSS, OP

    tag = uuid.uuid4().hex[:5]
    only = f"Zeta Request Only {tag}"
    rfqs.create({"customer": only, "subject": "gaskets", "contact_email": f"buyer@zeta-{tag}.test", "items": [{"description": "gasket", "quantity": 5}]}, OP, announce=False)
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"C-{tag}", {"customer_name": f"Zeta Account {tag}", "email": f"ap@zeta-acct-{tag}.test"})
    out = client.get("/api/v1/customers/suggest", params={"q": "zeta"}, headers=H("OPERATOR")).json()
    by = {i["name"]: i for i in out["items"]}
    assert by[only]["source"] == "quote_request" and by[only]["in_accounts"] is False and by[only]["requests"] == 1 and by[only]["add_to_contacts"]["path"] == "/api/v1/customers/promote"
    assert by[f"Zeta Account {tag}"]["source"] == "account" and by[f"Zeta Account {tag}"]["id"] == f"customer:C-{tag}" and "add_to_contacts" not in by[f"Zeta Account {tag}"]
    assert client.get("/api/v1/customers/suggest", params={"q": "z"}, headers=H("OPERATOR")).json()["items"] == []
    assert client.get("/api/v1/customers/suggest", params={"q": "zeta"}, headers=H("VIEWER")).status_code == 403
    # promote: operators cannot; a manager previews, then confirms with the version
    assert client.post("/api/v1/customers/promote", json={"name": only}, headers=H("OPERATOR")).status_code == 403
    prev = client.post("/api/v1/customers/promote", json={"name": only, "email": f"buyer@zeta-{tag}.test"}, headers=H("MANAGER")).json()
    assert prev["added"] is False and prev["version"]
    assert client.post("/api/v1/customers/promote", json={**prev["confirm"]["body"], "email": "other@zeta.test"}, headers=H("MANAGER")).status_code == 422
    done = client.post("/api/v1/customers/promote", json=prev["confirm"]["body"], headers=H("MANAGER")).json()
    assert done["added"] is True and done["account_id"].startswith("customer:REQ-")
    again = client.get("/api/v1/customers/suggest", params={"q": "zeta request"}, headers=H("OPERATOR")).json()["items"]
    assert again[0]["name"] == only and again[0]["in_accounts"] is True
    assert client.post("/api/v1/customers/promote", json={"name": only}, headers=H("MANAGER")).status_code == 422          # already in Contacts: use it


def test_a_customer_with_no_quote_contact_gets_one_add_button_that_a_manager_can_run(client, monkeypatch):
    from app.core.container import get_entity_matcher

    tag = uuid.uuid4().hex[:5]
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"C-{tag}", {"customer_name": f"Acct Only {tag}", "email": f"accounts.payable@acctonly-{tag}.test"})
    rows = {r["name"]: r for r in client.get("/api/v1/contacts", params={"kind": "customer", "q": f"Acct Only {tag}"}, headers=H("MANAGER")).json()["items"]}
    a = rows[f"Acct Only {tag}"]["add_quote_contact"]
    assert a["method"] == "POST" and a["path"] == "/api/v1/customers/quote-contact" and a["body"]["company"] == f"Acct Only {tag}" and a["needs_input"] == ["name", "email"] and a["locked_reason"] is None and a["role"] == "OPERATOR"
    path = a["path"].replace("/api/v1", "/api/v1")
    body = {**a["body"], "name": "Quinn Quotes", "email": f"quinn@acctonly-{tag}.test"}
    assert client.post(path, json=body, headers=H("VIEWER")).status_code == 403
    prev = client.post(path, json=body, headers=H("OPERATOR")).json()
    assert prev["added"] is False and prev["version"]
    bad = client.post(path, json={**body, "email": f"accounts@acctonly-{tag}.test", "confirm": True, "version": prev["version"]}, headers=H("OPERATOR"))
    assert bad.status_code == 422
    assert client.post(path, json={**body, "confirm": True, "version": "stale"}, headers=H("OPERATOR")).status_code == 422
    ok = client.post(path, json={**body, "confirm": True, "version": prev["version"]}, headers=H("OPERATOR"))
    assert ok.status_code == 200 and ok.json()["added"] is True
    page = client.get(f"/api/v1/accounts/customer:C-{tag}", headers=H("MANAGER")).json()
    assert page["primary_contact"]["email"] == f"quinn@acctonly-{tag}.test" and page["accounts_email"] == f"accounts.payable@acctonly-{tag}.test"


def test_request_only_customers_are_listed_read_only_with_source(client):
    tag = uuid.uuid4().hex[:5]
    r = client.post("/api/v1/rfqs", json={"customer": f"Only On Request {tag}", "contact_email": f"buyer@onlyreq-{tag}.test", "subject": "Brackets"}, headers=H("MANAGER"))
    assert r.status_code in (200, 201), r.text
    plain = client.get("/api/v1/contacts", params={"kind": "customer", "q": f"Only On Request {tag}"}, headers=H("OPERATOR")).json()
    assert not plain["items"]
    more = client.get("/api/v1/contacts", params={"kind": "customer", "q": f"Only On Request {tag}", "include_requests": True}, headers=H("OPERATOR")).json()
    row = more["items"][0]
    assert row["source"] == "quote_request" and row["account_id"] is None and row["add_to_contacts"]["path"] == "/api/v1/customers/promote"
