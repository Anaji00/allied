"""Spec B: POST /leads/{id}/make-customer. Temporary database and temporary customer list; nothing is sent; nothing is written to Sage or monday; the lead is never deleted or archived."""
import smtplib
import socket
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB, LeadDB, LeadDoNotContactDB, RecordOwnerDB, VendorContactDB
from app.services import leads
from tests.conftest import staff_token

BOSS = {"email": "boss.mk@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    """Anything that tries to leave the machine fails the test."""
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"mk-{role.lower()}@alliedweldingsystems.com", role)}


def _lead(company=None, email=None):
    tag = uuid.uuid4().hex[:6]
    company = company or f"Brightside Quarry {tag}"
    email = email or f"jo@brightside-{tag}.test"
    got = leads.add_lead({"company": company, "name": "Jo Buyer", "email": email, "source": "manual", "consent_note": "asked us to quote"}, BOSS)
    return got["id"], company, email, tag


def _post(client, lead_id, role="OPERATOR", **body):
    return client.post(f"/api/v1/leads/{lead_id}/make-customer", json=body, headers=H(role))


def _status(lead_id):
    with SessionLocal() as db:
        return db.get(LeadDB, lead_id).status


def test_new_account_created_contact_copied_status_unchanged_and_idempotent(client):
    lead_id, company, email, tag = _lead()
    before = _status(lead_id)
    r = _post(client, lead_id, sage_customer_id=f"BQ{tag}", owner="karissa@alliedweldingsystems.com")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["created"] is True and out["linked_existing"] is False and out["account"] == {"id": f"customer:BQ{tag}", "name": company, "kind": "customer"} and out["lead"] == {"id": lead_id, "status": before}
    assert f"BQ{tag}" in get_entity_matcher().customers_cache and _status(lead_id) == before
    acc = client.get(f"/api/v1/accounts/{out['account']['id']}", headers=H()).json()
    assert any(p["email"] == email and "vendor contacts" in p["sources"] for p in acc["people"])
    with SessionLocal() as db:
        note = db.query(VendorContactDB).filter(VendorContactDB.company == company, VendorContactDB.email == email).first().notes
        assert "source: manual" in note and "consent: asked us to quote" in note
        assert db.query(RecordOwnerDB).filter_by(item_kind="customer", item_ref=f"BQ{tag}").first().owner == "karissa@alliedweldingsystems.com"
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "LEAD_MADE_CUSTOMER", AuditLogDB.resource_id == str(lead_id)).count() == 1
        assert db.get(LeadDB, lead_id).archived_at is None
    again = _post(client, lead_id).json()                                                  # a second call: the same account, nothing new
    assert again["created"] is False and again["account"]["id"] == out["account"]["id"] and again["linked_existing"] is True
    with SessionLocal() as db:
        assert db.query(VendorContactDB).filter(VendorContactDB.company == company, VendorContactDB.email == email).count() == 1


def test_mark_won_is_the_only_thing_that_changes_the_status(client):
    lead_id, company, email, tag = _lead()
    r = _post(client, lead_id, mark_won=True, sage_customer_id=f"WN{tag}")
    assert r.status_code == 200 and r.json()["lead"]["status"] == "Won" and _status(lead_id) == "Won"


def test_a_company_that_looks_like_an_existing_account_is_a_409_with_candidates(client, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"EX-{tag}", {"customer_id": f"EX-{tag}", "customer_name": f"Granite Works {tag}", "email": f"buyer@granite-{tag}.test", "contact_name": "Pat"})
    by_name, _, _, _ = _lead(company=f"Granite Works {tag}", email=f"x@elsewhere-{tag}.test")
    r = _post(client, by_name)
    assert r.status_code == 409 and r.json()["detail"]["duplicate_candidates"][0]["id"] == f"customer:EX-{tag}" and r.json()["detail"]["duplicate_candidates"][0]["matched_by"] == "name"
    by_domain, _, _, _ = _lead(company=f"Another Name {tag}", email=f"zed@granite-{tag}.test")
    r2 = _post(client, by_domain)
    assert r2.status_code == 409 and r2.json()["detail"]["duplicate_candidates"][0]["matched_by"] == "mail domain"
    assert f"LEAD-{by_domain}" not in get_entity_matcher().customers_cache


def test_account_id_links_to_the_existing_customer_without_creating_one(client, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"LK-{tag}", {"customer_id": f"LK-{tag}", "customer_name": f"Marble Co {tag}", "email": "", "contact_name": ""})
    lead_id, company, email, _ = _lead(company=f"Marble Co {tag}")
    before = len(get_entity_matcher().customers_cache)
    r = _post(client, lead_id, account_id=f"customer:LK-{tag}")
    assert r.status_code == 200 and r.json()["created"] is False and r.json()["linked_existing"] is True and r.json()["account"]["id"] == f"customer:LK-{tag}"
    assert len(get_entity_matcher().customers_cache) == before
    assert _post(client, _lead()[0], account_id="customer:NOPE-1").status_code == 404
    assert _post(client, _lead()[0], account_id="vendor:V-1").status_code == 422


def test_force_new_needs_a_manager_and_a_reason_and_then_makes_a_new_account(client, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"FN-{tag}", {"customer_id": f"FN-{tag}", "customer_name": f"Slate Mill {tag}", "email": "", "contact_name": ""})
    lead_id, _, _, _ = _lead(company=f"Slate Mill {tag}")
    assert _post(client, lead_id, role="OPERATOR", force_new=True, reason="really different plant").status_code == 403
    assert _post(client, lead_id, role="MANAGER", force_new=True).status_code == 403
    ok = _post(client, lead_id, role="MANAGER", force_new=True, reason="a different plant with its own buyer", sage_customer_id=f"SM{tag}")
    assert ok.status_code == 200 and ok.json()["created"] is True and ok.json()["duplicate_candidates"]
    with SessionLocal() as db:
        assert "forced: a different plant" in db.query(AuditLogDB).filter(AuditLogDB.action == "LEAD_MADE_CUSTOMER", AuditLogDB.resource_id == str(lead_id)).first().detail


def test_roles_unknown_leads_and_odd_input(client):
    lead_id, _, _, tag = _lead()
    assert _post(client, lead_id, role="VIEWER").status_code == 403
    assert client.post(f"/api/v1/leads/{lead_id}/make-customer", json={}).status_code in (401, 403)
    assert _post(client, 99999999).status_code == 404
    with SessionLocal() as db:
        db.get(LeadDB, lead_id).archived_at = datetime.now(timezone.utc)
        db.commit()
    assert _post(client, lead_id).status_code == 404
    other, _, _, _ = _lead()
    assert _post(client, other, sage_customer_id="bad id!").status_code == 422
    assert _post(client, other, owner="not an email").status_code == 422


def test_do_not_contact_stays_on_and_nothing_goes_to_sage_or_monday(client, monkeypatch):
    from app.services import monday_push

    lead_id, company, email, tag = _lead()
    leads.add_dnc(email, BOSS, "asked us to stop")
    staged = []
    monkeypatch.setattr(monday_push, "stage", lambda *a, **k: staged.append(a) or None)
    r = _post(client, lead_id, sage_customer_id=f"DN{tag}")
    assert r.status_code == 200 and staged == []
    with SessionLocal() as db:
        assert db.query(LeadDoNotContactDB).filter_by(value=email.lower()).count() == 1
        assert db.get(LeadDB, lead_id).archived_at is None
