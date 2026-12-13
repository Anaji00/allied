"""A company's primary contact is whoever handles quotes and sales; an accounts address is only the invoice contact (accounts_email). Temp DB; the master list is patched with fake companies."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import VendorContactDB
from app.services import accounts
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def _make(monkeypatch, row):
    tag = uuid.uuid4().hex[:5]
    cid = f"C-{tag}"
    monkeypatch.setitem(get_entity_matcher().customers_cache, cid, {"customer_name": f"Prime Co {tag}", **row})
    return cid, f"Prime Co {tag}"


def _page(client, cid):
    h = {"Authorization": "Bearer " + staff_token("pc-mgr@alliedweldingsystems.com", "MANAGER")}
    return client.get(f"/api/v1/accounts/customer:{cid}", headers=h).json()


def test_accounts_address_in_the_master_row_is_not_the_primary_contact(client, monkeypatch):
    cid, name = _make(monkeypatch, {"email": "accounts.payable@primeco.test", "phone": "555-0100"})
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Quinn Quotes", company=name, email="quinn@primeco.test", phone="555-0111"))
        db.commit()
    d = _page(client, cid)
    assert d["primary_contact"]["email"] == "quinn@primeco.test" and d["primary_contact"]["name"] == "Quinn Quotes"
    assert d["accounts_email"] == "accounts.payable@primeco.test"
    assert d["primary_contact"]["email"] != d["accounts_email"]


def test_explicit_quote_email_wins_and_only_accounts_means_no_primary(client, monkeypatch):
    cid, _ = _make(monkeypatch, {"email": "buyer@primeco2.test", "contact_name": "Bo Buyer", "quote_email": "rfq@primeco2.test", "shipping_email": "receiving@primeco2.test"})
    d = _page(client, cid)
    assert d["primary_contact"]["email"] == "rfq@primeco2.test" and d["primary_contact"]["why"] == "the quote contact on file"
    assert d["shipping_email"] == "receiving@primeco2.test" and d["accounts_email"] is None
    cid2, _ = _make(monkeypatch, {"email": "invoices@onlyacct.test"})
    d2 = _page(client, cid2)
    assert d2["primary_contact"] is None and d2["accounts_email"] == "invoices@onlyacct.test" and "accounts address" in d2["primary_contact_note"]


def test_contact_roles_prefers_person_over_role_mailbox():
    people = [{"name": None, "email": "billing@x.test", "phone": None, "purpose": "invoices", "sources": ["master list"]},
              {"name": "Pat", "email": "pat@x.test", "phone": None, "purpose": None, "sources": ["vendor contacts"]}]
    out = accounts.contact_roles({}, people)
    assert out["primary_contact"]["email"] == "pat@x.test" and out["accounts_email"] == "billing@x.test"
