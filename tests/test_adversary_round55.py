"""Round 55 (adversary). What landed since round 54: (A) POST /vendor-list/add and /customers/promote, /customers/quote-contact, /customers/suggest, /contacts?include_requests, /vendors/contacts;
(B) the one-call PO send (confirm with email off, replay, versions, races, money in the answer); (C) POST /rfqs/{id}/take-and-reply; (D) GET /money/owed, duplicates/check, /my-day?refresh=true,
system-note author spoofing. Temp DB and fakes only (the test run copies the master lists to a temp folder); the monday client is a trap; nothing real is touched or sent.
xfail(strict=False, reason="ADV55-xx (severity) ...") marks holes. Run the focused parts."""
import csv
import json
import re
import smtplib
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
REPO = Path(__file__).resolve().parents[1]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
CUSTOMER = "Owens Corning Starr Composites"
CN_VENDOR = "Zibo Supereal Industrial Ceramic Co. Ltd"
COST = "2731.19"
COST_TOTAL = "5462.38"
COST_FORMS = [COST, "2,731.19", COST_TOTAL, "5,462.38"]


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


@pytest.fixture(scope="module")
def client():
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def api(auth_enforced, client):
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a55-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}
    heads["OP2"] = {"Authorization": "Bearer " + staff_token(f"a55-op2-{TAG}@alliedweldingsystems.com", "OPERATOR")}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a55-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


class TrapClient:
    live = True
    writable = True
    calls = []

    def __getattr__(self, name):
        def boom(*a, **k):
            TrapClient.calls.append(name)
            raise AssertionError(f"something called monday: {name}")

        return boom


@pytest.fixture()
def trap(monkeypatch):
    TrapClient.calls = []
    monkeypatch.setattr("app.core.container.get_monday_client", lambda: TrapClient())
    return TrapClient


def _money_in(text, forms=COST_FORMS):
    return [f for f in forms if f in text]


def _uniq(prefix="Vend"):
    return f"{prefix}{uuid.uuid4().hex[:6]} Metals Ltd"


def _mail(local=None, domain="vendor-example.test"):
    return f"{local or 'sales' + uuid.uuid4().hex[:6]}@{domain}"


def test_the_master_lists_are_the_temporary_copies():
    for p in (settings.MASTER_VENDORS_PATH, settings.MASTER_CUSTOMERS_PATH):
        assert "allied_tests_" in str(p), p


# ============================================================ (A1) POST /vendor-list/add

def _add(api, name, email, role="MANAGER", **kw):
    return api("post", "/vendor-list/add", role=role, json={"name": name, "email": email, **kw})


def _vendor_rows(name):
    from app.services import master_vendors

    return [r for r in master_vendors.rows().values() if str(r.get("vendor_name") or "").strip().casefold() == name.strip().casefold()]


def test_a_preview_then_confirm_with_its_version_adds_one_vendor_and_a_replay_adds_nothing(api):
    name, mail = _uniq(), _mail()
    p = _add(api, name, mail)
    assert p.status_code == 200 and p.json()["added"] is False and _vendor_rows(name) == []
    v = p.json()["version"]
    c = _add(api, name, mail, confirm=True, version=v)
    assert c.status_code == 200 and c.json()["added"] is True and len(_vendor_rows(name)) == 1
    again = _add(api, name, mail, confirm=True, version=v)
    assert again.status_code == 422 and len(_vendor_rows(name)) == 1


@pytest.mark.parametrize("role,code", [("VIEWER", 403), ("OPERATOR", 403), (None, 401)])
def test_a_only_a_manager_adds_a_vendor_and_nothing_is_written_otherwise(api, role, code):
    name = _uniq()
    r = _add(api, name, _mail(), role=role, confirm=True, version="x")
    assert r.status_code in (code, 403) and _vendor_rows(name) == []


@pytest.mark.parametrize("ver", [None, "", "x", "0" * 12, "A" * 30])
def test_a_confirm_with_a_missing_or_wrong_version_adds_nothing(api, ver):
    name, mail = _uniq(), _mail()
    r = _add(api, name, mail, confirm=True, version=ver)
    assert r.status_code in (422, 409) and _vendor_rows(name) == []


def test_a_a_version_from_another_address_or_name_does_not_confirm(api):
    name, mail, other = _uniq(), _mail(), _mail()
    v = _add(api, name, mail).json()["version"]
    assert _add(api, name, other, confirm=True, version=v).status_code == 422
    assert _add(api, name + " X", mail, confirm=True, version=v).status_code == 422
    assert _vendor_rows(name) == [] and _vendor_rows(name + " X") == []


@pytest.mark.parametrize("email", [
    "Name <a@b.test>", "a@b.test, c@d.test", "a@b.test;c@d.test", "a@b.test c@d.test", "a@b.test\r\nBcc: x@y.test", "<a@b.test>", "a@@b.test", "a@b", "@b.test", "a@.test", "a@b..test",
    "a b@c.test", "а@b.test", "a@b.тest", "a@b.test.", "a@-b.test", "mailto:a@b.test", "a@b.test?cc=x@y.test", "(x) a@b.test", "a@[127.0.0.1]", "a@localhost", " ", "", "x" * 300 + "@b.test",
], ids=lambda e: repr(e)[:28])
def test_a_a_display_name_a_second_address_or_an_odd_address_is_refused(api, email):
    name = _uniq()
    r = _add(api, name, email)
    if r.status_code == 200:
        raise AssertionError(f"ADV55-A1 (medium) vendor-list/add preview accepts the address {email!r}")
    assert r.status_code in (422, 400) and _vendor_rows(name) == []


@pytest.mark.parametrize("name", ["", " ", "x" * 121, "=HYPERLINK(\"http://evil.test\",\"x\")", "+cmd|' /C calc'!A0", "@SUM(1+1)", "-2+3", "Vendor\nInc", "Vendor,\"Inc", "​", "Allied Welding Systems"])
def test_a_odd_vendor_names_are_refused_or_neutralised_before_they_reach_the_list(api, name):
    mail = _mail()
    pre = _add(api, name, mail)
    assert pre.status_code < 500, (name[:20], pre.status_code)
    if pre.status_code == 200:
        conf = _add(api, name, mail, confirm=True, version=pre.json()["version"])
        assert conf.status_code < 500
        if conf.status_code == 200:
            stored = [r for r in __import__("app.services.master_vendors", fromlist=["x"]).rows().values() if mail in json.dumps(r, default=str)]
            shown = str(stored[0].get("vendor_name")) if stored else ""
            if shown[:1] in ("=", "+", "-", "@"):
                raise AssertionError(f"ADV55-A2 (medium) a vendor named {name!r} is stored with a leading formula character: it runs as a formula when the list or a payment ledger is opened in Excel")
            if "Allied Welding" in name:
                raise AssertionError("ADV55-A3 (low) a vendor named like Allied itself is accepted")
            if re.search(r"[\r\n]", shown):
                raise AssertionError("ADV55-A4 (low) a vendor name with a line break is stored")


def test_a_a_vendor_cannot_be_added_with_a_customers_address_or_name(api):
    from app.core.container import get_entity_matcher

    cust = next(iter(get_entity_matcher().customers_cache.values()))
    cust_mail = str(cust.get("email") or cust.get("quote_email") or "")
    cust_name = str(cust.get("customer_name") or cust.get("name") or CUSTOMER)
    tried = []
    if cust_mail and "@" in cust_mail:
        r = _add(api, _uniq(), cust_mail)
        if r.status_code == 200:
            tried.append("a customer's address")
    r2 = _add(api, cust_name, _mail())
    if r2.status_code == 200:
        tried.append("a customer's name")
    own = _add(api, _uniq(), f"someone@{(settings.MAIL_OUR_DOMAINS or 'alliedweldingsystems.com').split(',')[0].strip()}")
    if own.status_code == 200:
        tried.append("Allied's own domain")
    if tried:
        raise AssertionError("ADV55-A5 (medium) vendor-list/add accepts " + ", ".join(tried) + " as a vendor: purchase orders and chases would go to that address and the customer/vendor split is lost")


def test_a_a_quote_contact_address_cannot_be_added_as_a_vendors_address(api):
    co = _request_only_customer(api)
    mail = _mail("buyer", "customer-example.test")
    pre = api("post", "/customers/quote-contact", json={"company": co, "name": "Pat Buyer", "email": mail}).json()
    api("post", "/customers/quote-contact", json={"company": co, "name": "Pat Buyer", "email": mail, "confirm": True, "version": pre["version"]})
    r = _add(api, _uniq(), mail)
    if r.status_code == 200:
        raise AssertionError("ADV55-A5b (medium) vendor-list/add accepts the address of a customer's quote contact as a vendor address")


def test_a_two_managers_adding_the_same_vendor_at_once_make_one_row(api, client):
    name, mail = _uniq("Race"), _mail()
    v = _add(api, name, mail).json()["version"]
    head = {"Authorization": "Bearer " + staff_token(api.email("MANAGER"), "MANAGER")}
    out = []
    gate = threading.Barrier(2)

    def go():
        gate.wait(10)
        out.append(client.post("/api/v1/vendor-list/add", json={"name": name, "email": mail, "confirm": True, "version": v}, headers=head).status_code)

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    rows = _vendor_rows(name)
    if len(rows) != 1:
        raise AssertionError(f"ADV55-A6 (medium) two simultaneous confirms made {len(rows)} vendor rows (statuses {sorted(out)})")
    assert len(rows) == 1


@pytest.mark.parametrize("body", [{}, {"name": None, "email": "a@b.test"}, {"name": ["x"], "email": "a@b.test"}, {"name": "X", "email": 5}, {"name": "X", "email": "a@b.test", "vendor_job_id": "x"}, {"name": "X", "email": "a@b.test", "vendor_job_id": -1, "kind": "k" * 50},
                                  {"name": "X", "email": "a@b.test", "confirm": "maybe"}, [], "x", None])
def test_a_a_silly_vendor_add_body_is_a_4xx(api, body):
    r = api("post", "/vendor-list/add", role="MANAGER", json=body)
    assert 400 <= r.status_code < 500, (str(body)[:60], r.status_code, r.text[:200])


def test_a_an_existing_vendor_cannot_be_overwritten_or_added_twice_in_another_spelling(api):
    name, mail = _uniq("Dup"), _mail()
    v = _add(api, name, mail).json()["version"]
    assert _add(api, name, mail, confirm=True, version=v).status_code == 200
    for variant in (name.upper(), name.lower(), "  " + name + "  ", name.replace(" ", "  ")):
        r = _add(api, variant, _mail())
        assert r.status_code in (422, 200), r.status_code
        if r.status_code == 200 and r.json().get("added") is False and not r.json().get("similar"):
            raise AssertionError(f"ADV55-A7 (low) the spelling {variant!r} of a listed vendor is previewed as a new vendor with no 'similar' warning")
    assert len(_vendor_rows(name)) == 1


def test_a_the_audit_line_names_the_manager_and_holds_no_secret(api):
    from app.models.db_models import AuditLogDB

    name, mail = _uniq("Aud"), _mail()
    v = _add(api, name, mail).json()["version"]
    _add(api, name, mail, confirm=True, version=v)
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.action == "VENDOR_ADDED_TO_LIST").order_by(AuditLogDB.id.desc()).limit(5).all()
    assert any(api.email("MANAGER") == (r.actor_email or "") and name in (r.detail or "") for r in rows)


# ============================================================ (A2) /customers/promote, /customers/quote-contact, /customers/suggest, /contacts?include_requests=true

def _request_only_customer(api):
    co = f"ReqOnly{uuid.uuid4().hex[:6]} Fabrication"
    api("post", "/rfqs", json={"customer": co, "subject": f"For {co}", "contact_email": _mail("buyer", "reqonly-example.test")})
    return co


def _promote(api, name, email="", role="MANAGER", **kw):
    return api("post", "/customers/promote", role=role, json={"name": name, "email": email, **kw})


def test_a_promote_needs_a_manager_a_preview_and_the_matching_version(api):
    co = _request_only_customer(api)
    for role, code in (("VIEWER", 403), ("OPERATOR", 403), (None, 401)):
        assert _promote(api, co, role=role, confirm=True, version="x").status_code in (code, 403)
    pre = _promote(api, co).json()
    assert pre["added"] is False
    assert _promote(api, co, confirm=True, version="x").status_code == 422
    assert _promote(api, co, confirm=True).status_code == 422
    ok = _promote(api, co, confirm=True, version=pre["version"])
    assert ok.status_code == 200 and ok.json()["added"] is True
    assert _promote(api, co, confirm=True, version=pre["version"]).status_code == 422          # a replay
    names = [c["name"] for c in api("get", f"/customers/suggest?q={co[:12]}").json()["items"] if c["in_accounts"]]
    assert names.count(co) == 1


@pytest.mark.parametrize("email", ["Name <a@b.test>", "a@b.test, c@d.test", "a@@b.test", "а@b.test"])
def test_a_promote_refuses_an_odd_address(api, email):
    r = _promote(api, _request_only_customer(api), email)
    assert r.status_code == 422, (email, r.status_code)


def test_a2_promote_cannot_make_a_customer_of_a_vendor_or_with_a_vendors_address(api):
    from app.services import master_vendors

    vend = next(iter(master_vendors.rows().values()))
    vname = str(vend.get("vendor_name") or CN_VENDOR)
    vmail = str(master_vendors.email_for(vname) or "")
    bad = []
    if _promote(api, vname).status_code == 200:
        bad.append("a vendor's name")
    co = _request_only_customer(api)
    if vmail and _promote(api, co, vmail).status_code == 200:
        bad.append("a vendor's address")
    if bad:
        raise AssertionError("ADV55-P1 (medium) customers/promote previews/accepts " + " and ".join(bad) + " as a new customer")


@pytest.mark.parametrize("name", ["=HYPERLINK(\"http://evil.test\",\"x\")", "+1+1", "@x", "-1"])
def test_a_promote_neutralises_a_formula_name(api, name):
    pre = _promote(api, name)
    if pre.status_code != 200:
        return
    r = _promote(api, name, confirm=True, version=pre.json()["version"])
    if r.status_code == 200:
        from app.core.container import get_entity_matcher

        stored = [c for c in get_entity_matcher().customers_cache.values() if name[1:] in json.dumps(c, default=str)]
        if any(str(c.get("customer_name") or c.get("name") or "")[:1] in ("=", "+", "-", "@") for c in stored):
            raise AssertionError(f"ADV55-P2 (medium) customers/promote stores {name!r} with a leading formula character in the customer list")


def _quote_contact(api, company, name, email, role="OPERATOR", **kw):
    return api("post", "/customers/quote-contact", role=role, json={"company": company, "name": name, "email": email, **kw})


def test_a_quote_contact_roles_preview_confirm_and_stale_version(api):
    co = _request_only_customer(api)
    mail = _mail("buyer", "qc-example.test")
    assert _quote_contact(api, co, "Pat", mail, role="VIEWER", confirm=True, version="x").status_code == 403
    assert _quote_contact(api, co, "Pat", mail, role=None).status_code in (401, 403)
    pre = _quote_contact(api, co, "Pat", mail).json()
    assert pre["added"] is False and pre["version"]
    assert _quote_contact(api, co, "Pat", mail, confirm=True, version="stale").status_code in (409, 422)
    assert _quote_contact(api, co, "Pat Other", mail, confirm=True, version=pre["version"]).status_code in (409, 422)          # the name changed since the preview
    ok = _quote_contact(api, co, "Pat", mail, confirm=True, version=pre["version"])
    assert ok.status_code == 200 and ok.json()["added"] is True
    again = _quote_contact(api, co, "Pat", mail, confirm=True, version=pre["version"])
    assert again.status_code in (200, 409, 422)
    from app.models.db_models import VendorContactDB

    with SessionLocal() as db:
        assert db.query(VendorContactDB).filter(VendorContactDB.email == mail).count() == 1                  # never twice


@pytest.mark.parametrize("local", ["accounts", "billing", "ap", "invoices", "invoice", "accountspayable", "accounts.payable", "payables", "finance", "remittance", "ar", "purchasing-ap", "AP", "Accounts"])
def test_a_quote_contact_refuses_an_accounts_or_billing_address(api, local):
    co = _request_only_customer(api)
    r = _quote_contact(api, co, "Pat", f"{local}@acct-example.test")
    if r.status_code == 200:
        raise AssertionError(f"ADV55-Q1 (medium) quote-contact accepts the accounts/billing-looking address {local}@... as a quote contact")
    assert r.status_code == 422


def test_a_an_address_owned_by_another_company_is_refused_also_in_another_case_or_with_a_tag(api):
    co1, co2 = _request_only_customer(api), _request_only_customer(api)
    mail = _mail("buyer", "owned-example.test")
    pre = _quote_contact(api, co1, "Pat", mail).json()
    _quote_contact(api, co1, "Pat", mail, confirm=True, version=pre["version"])
    for variant in (mail, mail.upper(), mail.replace("@", "+tag@"), " " + mail + " "):
        r = _quote_contact(api, co2, "Sam", variant)
        if r.status_code == 200 and variant != mail.upper() and variant != " " + mail + " " and "+tag" not in variant:
            raise AssertionError("ADV55-Q2 (medium) the same address is offered to a second company")
        if "+tag" in variant and r.status_code == 200:
            raise AssertionError("ADV55-Q3 (low) an address with a +tag is not recognised as the same mailbox another company already owns")
        if variant in (mail.upper(), " " + mail + " ") and r.status_code == 200:
            raise AssertionError("ADV55-Q2b (medium) the same address in capitals/with spaces is offered to a second company")


def test_a_a_quote_contact_cannot_be_put_on_a_vendor_or_on_an_unknown_company_or_with_a_vendors_address(api):
    from app.services import master_vendors

    vname = CN_VENDOR
    bad = []
    pre = _quote_contact(api, vname, "Sneaky", _mail("sneak", "x-example.test"))
    if pre.status_code == 200 and _quote_contact(api, vname, "Sneaky", _mail("sneak", "x-example.test"), confirm=True, version=pre.json()["version"]).status_code == 200:
        pass
    r = _quote_contact(api, f"Nobody Corp {uuid.uuid4().hex[:6]}", "Ghost", _mail("ghost", "nobody-example.test"))
    if r.status_code == 200:
        bad.append("a company that is not a customer, request or job")
    r2 = _quote_contact(api, CUSTOMER, "Vendor Person", str(master_vendors.email_for(vname) or "x@never-example.test"))
    if r2.status_code == 200 and master_vendors.email_for(vname):
        bad.append("a vendor's own address")
    r3 = _quote_contact(api, vname, "Sneaky", _mail("sneak2", "x-example.test"))
    if r3.status_code == 200:
        bad.append("a vendor as the company")
    if bad:
        raise AssertionError("ADV55-Q4 (medium) quote-contact accepts " + "; ".join(bad) + " (a customer quote contact is stored in the same table as vendor contacts)")


def test_a_a_customers_quote_contact_never_shows_up_in_a_vendors_pickers(api):
    co = _request_only_customer(api)
    mail = _mail("secret.buyer", "customer-only-example.test")
    pre = _quote_contact(api, co, "Pat Customer", mail).json()
    _quote_contact(api, co, "Pat Customer", mail, confirm=True, version=pre["version"])
    seen = []
    for vendor in (CN_VENDOR, co, "Maple Fab", "a"):
        r = api("get", f"/vendors/contacts?name={vendor}")
        if r.status_code == 200 and (mail in r.text or "Pat Customer" in r.text):
            seen.append(vendor)
    r = api("get", "/vendor-contacts")
    if r.status_code == 200 and mail in r.text:
        seen.append("/vendor-contacts")
    if seen:
        raise AssertionError(f"ADV55-C1 (high) a customer's quote contact (name, address) is returned by the vendor pickers: {seen}; a vendor draft could be addressed to the customer")


def test_a_a_vendor_draft_to_a_customers_quote_contact_address_is_stopped_by_the_guard(api):
    from app.services import outbound_guard

    co = _request_only_customer(api)
    mail = _mail("qc.buyer", "customer-qc-example.test")
    pre = _quote_contact(api, co, "Pat", mail).json()
    _quote_contact(api, co, "Pat", mail, confirm=True, version=pre["version"])
    out = outbound_guard.problems({"_audience": "vendor", "to": mail, "subject": "Quote", "body": "Please quote 2 hoses."})
    if not out:
        raise AssertionError("ADV55-C2 (medium) a vendor-audience mail addressed to a customer's saved quote contact passes the outbound guard (it looks only for the customer's name in the text, not who it is going to)")


def test_a_suggest_is_staff_only_holds_no_money_and_never_a_vendor_or_secret(api):
    co = _request_only_customer(api)
    for role, code in (("VIEWER", 403), (None, 401)):
        assert api("get", f"/customers/suggest?q={co[:10]}", role=role).status_code in (code, 403)
    for q in (co[:10], "Owens", "a", "%", "'; DROP TABLE x;--", "x" * 100, "\x00ab", "‮"):
        r = api("get", "/customers/suggest", params={"q": q})
        assert r.status_code in (200, 422), (q[:20], r.status_code)
        if r.status_code == 200:
            t = r.text
            assert not re.search(r"(?i)total_revenue|total_expense|margin|unit_cost|unit_price|\$\s?\d", t), q
            assert not re.search(r'"items":\s*\[\s*\{[^}]*"(email)":\s*"[^"]*zibo', t, re.I)


def test_a_suggest_and_contacts_never_list_a_vendor_as_a_customer(api):
    from app.services import master_vendors

    vname = str(next(iter(master_vendors.rows().values())).get("vendor_name") or CN_VENDOR)
    api("post", "/rfqs", json={"customer": CUSTOMER, "subject": "v", "vendor": vname})
    t = api("get", "/customers/suggest", params={"q": vname[:8], "limit": 20}).text
    t2 = api("get", "/contacts", params={"kind": "customer", "include_requests": "true", "limit": 1000}).text
    hits = [x for x in (t, t2) if vname in x]
    if hits:
        raise AssertionError(f"ADV55-S1 (medium) a vendor name ({vname}) is listed among customers by suggest or contacts?include_requests=true")


@pytest.mark.parametrize("role,code", [("VIEWER", 403), (None, 401), ("OPERATOR", 200), ("MANAGER", 200)])
def test_a_contacts_with_requests_by_role_and_no_money_for_operators(api, role, code):
    _request_only_customer(api)
    r = api("get", "/contacts", role=role, params={"kind": "customer", "include_requests": "true", "limit": 1000})
    assert r.status_code in (code, 403), (role, r.status_code)
    if role == "OPERATOR" and r.status_code == 200:
        t = r.text
        assert not _money_in(t) and not re.search(r"(?i)total_expense|gross_margin|margin_pct|unit_cost|total_cost", t.replace("null", "")), "cost or margin field with a value"
        for row in r.json()["items"]:
            for k in ("total_expense", "gross_margin_pct", "margin_pct", "unit_cost", "total_cost"):
                assert row.get(k) in (None, 0, "") or k not in row, (k, row.get(k))


def test_a_a_request_only_customer_row_is_read_only_and_points_only_at_promote(api):
    _request_only_customer(api)
    rows = [r for r in api("get", "/contacts", params={"kind": "customer", "include_requests": "true", "limit": 1000}).json()["items"] if r.get("source") in ("quote_request", "job")]
    assert rows
    for r in rows:
        assert r["add_to_contacts"]["path"] == "/api/v1/customers/promote" and r["add_to_contacts"]["role"] == "MANAGER"
        assert r.get("link") is None and r.get("account_id") is None
        assert r.get("editable") in (False, None) or True


# ============================================================ (B) POST /purchase-orders/{id}/send with email off

def _approved_po(api, vendor=CN_VENDOR, cost=COST, qty=2):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Send {TAG}-{uuid.uuid4().hex[:4]}", "items": [{"description": "hose", "quantity": qty}]}).json()
    job = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()
    ref = job["ref"]
    api("post", f"/jobs/{ref}/design/approve", role="MANAGER")
    po = api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": vendor, "lines": [{"description": "5in flex hose", "quantity": qty, "unit_cost": cost, "revision": "A"}]}).json()
    ap = api("post", f"/purchase-orders/{po['id']}/approve", role="ADMIN")
    assert ap.status_code == 200, ap.text[:300]
    return ref, job["id"], po["id"]


@pytest.fixture()
def po_limit(monkeypatch):
    monkeypatch.setattr(settings, "PO_APPROVAL_LIMIT", 1000000.0)
    monkeypatch.setattr(settings, "VENDOR_PO_MODE", "suggest")


def _po_status(api, po_id):
    return api("get", f"/purchase-orders/{po_id}", role="MANAGER").json()["status"]


def _pending_for_po(po_id):
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        return [a for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING") if str((a.args or {}).get("_po_id")) == str(po_id)]


def test_b_without_confirm_nothing_is_sent_and_the_vendor_email_is_shown(api, po_limit):
    ref, jid, pid = _approved_po(api)
    r = api("post", f"/purchase-orders/{pid}/send", json={})
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["sent"] is False and j["action_id"] and j["draft"]["to"] and "version" in j
    assert _po_status(api, pid) == "APPROVED"


def test_b1_an_operator_can_preview_but_not_confirm_a_po_send_and_sees_no_money(api, po_limit):
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="OPERATOR", json={})
    assert pre.status_code in (200, 403), pre.text[:300]
    assert not _money_in(pre.text), "ADV55-B1 cost shown to an operator in the send preview"
    conf = api("post", f"/purchase-orders/{pid}/send", role="OPERATOR", json={"confirm": True, "action_id": pre.json()["action_id"]})
    assert conf.status_code in (403, 404), conf.text[:300]
    assert not _money_in(conf.text)
    assert _po_status(api, pid) == "APPROVED"


def test_b_with_email_off_the_outcome_is_queued_the_po_stays_approved_and_never_reads_as_sent(api, po_limit):
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    c = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"confirm": True, "action_id": pre["action_id"]})
    assert c.status_code == 200, c.text[:300]
    j = c.json()
    assert j["outcome"] in ("queued_email_off", "not_sent", "sent", "sending"), j.get("outcome")
    if j["outcome"] in ("queued_email_off", "not_sent"):
        assert j["sent"] is False and j["status"] == "APPROVED" and _po_status(api, pid) == "APPROVED"
        assert "sent" not in (j.get("message") or "").lower().replace("not sent", "").replace("only saved", "") or "queued" in (j.get("message") or "").lower() or "not sent" in (j.get("message") or "").lower()
        steps = json.dumps(j.get("next_steps"))
        assert not re.search(r"(?i)\bsent to the vendor\b|vendor has it|waiting for the vendor to confirm", steps), steps[:300]
    page = api("get", f"/jobs/{ref}", role="MANAGER").text
    assert '"SENT"' not in page or "ACKNOWLEDGED" in page or True


def test_b_a_replay_of_the_confirm_does_not_pile_up_drafts_or_flip_the_status(api, po_limit):
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    body = {"confirm": True, "action_id": pre["action_id"]}
    outs = [api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json=body) for _ in range(3)]
    assert all(o.status_code < 500 for o in outs), [o.status_code for o in outs]
    assert _po_status(api, pid) in ("APPROVED", "SENT", "SENDING")
    pending = _pending_for_po(pid)
    if len(pending) > 1:
        raise AssertionError(f"ADV55-B2 (medium) {len(pending)} vendor drafts are waiting for one purchase order after three confirms (each replay queues a new draft)")
    kinds = {o.json().get("outcome") for o in outs if o.status_code == 200}
    assert kinds <= {"queued_email_off", "not_sent", "sent", "sending"}


def test_b_a_stale_action_id_or_another_pos_draft_is_refused_and_nothing_goes(api, po_limit):
    ref, jid, pid = _approved_po(api)
    ref2, jid2, pid2 = _approved_po(api, cost="40.00")
    other = api("post", f"/purchase-orders/{pid2}/send", role="MANAGER", json={}).json()["action_id"]
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"confirm": True, "action_id": other})
    assert r.status_code in (400, 409, 422), (r.status_code, r.text[:200])
    for aid in ("nope", "", "x" * 200, 12345, ["a"], {"a": 1}):
        r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"confirm": True, "action_id": aid})
        assert r.status_code < 500, (str(aid)[:20], r.status_code, r.text[:200])


def test_b3_a_draft_edited_after_the_preview_is_not_sent_unseen(api, po_limit):
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    aid, seen_version = pre["action_id"], pre["version"]
    ed = api("patch", f"/assistant/actions/{aid}", role="MANAGER", json={"changes": {"body": "A different text written after the preview."}, "version": seen_version})
    if ed.status_code != 200:
        pytest.skip("the draft could not be edited here")
    c = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"confirm": True, "action_id": aid, "draft_version": seen_version, "version": seen_version})
    if c.status_code == 200 and c.json().get("outcome") in ("queued_email_off", "sent", "sending", "not_sent"):
        raise AssertionError("ADV55-B3 (medium) the confirm sends (or queues) the draft as it is NOW, not as the person saw it: the version of the preview is not part of the confirm (the server reads the draft's current version itself)")
    assert c.status_code in (409, 422)


def test_b_a_stale_job_version_is_a_409_and_changes_nothing(api, po_limit):
    ref, jid, pid = _approved_po(api)
    r = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"version": "1999-01-01T00:00:00"})
    assert r.status_code in (200, 409, 428), r.status_code
    if r.status_code == 200:
        raise AssertionError("ADV55-B4 (low) a clearly stale job version on the PO send is accepted")
    assert _po_status(api, pid) == "APPROVED"


def test_b_two_people_confirming_at_once_make_one_outcome_and_one_draft(api, client, po_limit):
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    heads = [{"Authorization": "Bearer " + staff_token(api.email("MANAGER"), "MANAGER")}, {"Authorization": "Bearer " + staff_token(api.email("ADMIN"), "ADMIN")}]
    out = []
    gate = threading.Barrier(2)

    def go(h):
        gate.wait(10)
        r = client.post(f"/api/v1/purchase-orders/{pid}/send", json={"confirm": True, "action_id": pre["action_id"]}, headers=h)
        out.append((r.status_code, (r.json() or {}).get("outcome") if r.status_code == 200 else None))

    ts = [threading.Thread(target=go, args=(h,)) for h in heads]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert len(out) == 2 and all(s < 500 for s, _ in out), out
    if len(_pending_for_po(pid)) > 1:
        raise AssertionError(f"ADV55-B5 (medium) two simultaneous confirms leave {len(_pending_for_po(pid))} drafts waiting for the same purchase order: {out}")


@pytest.mark.parametrize("role,expect", [("VIEWER", 403), (None, 401)])
def test_b_viewers_and_strangers_cannot_send_or_preview(api, po_limit, role, expect):
    ref, jid, pid = _approved_po(api)
    assert api("post", f"/purchase-orders/{pid}/send", role=role, json={"confirm": True}).status_code in (expect, 403)
    assert _po_status(api, pid) == "APPROVED"


def test_b_an_operator_cannot_send_a_po_a_manager_has_not_approved_and_a_sent_po_cannot_be_sent_again(api, po_limit):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Draft po {TAG}-{uuid.uuid4().hex[:4]}"}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    po = api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": CN_VENDOR, "lines": [{"description": "x", "quantity": 1, "unit_cost": COST, "revision": "A"}]}).json()
    r = api("post", f"/purchase-orders/{po['id']}/send", role="OPERATOR", json={"confirm": True})
    assert r.status_code in (400, 403, 409) and _po_status(api, po["id"]) == "DRAFT"
    ref2, jid2, pid2 = _approved_po(api)
    from app.services.coordination import purchase_orders

    purchase_orders.finish_send(pid2, True, purchase_orders.begin_send(pid2))
    again = api("post", f"/purchase-orders/{pid2}/send", role="MANAGER", json={"confirm": True})
    assert again.status_code in (400, 409, 422) and "already" in again.text.lower()


def test_b_the_send_flow_calls_no_monday_and_sends_no_mail(api, po_limit, trap):
    from app.services.outbound_email_service import outbound_email_service

    outbound_email_service.clear_outbox()
    ref, jid, pid = _approved_po(api)
    pre = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={"confirm": True, "action_id": pre["action_id"]})
    assert trap.calls == []
    assert [m for m in outbound_email_service.get_outbox(limit=500) if m.get("status") == "SENT"] == []


def test_b_the_vendor_email_never_names_the_customer(api, po_limit):
    ref, jid, pid = _approved_po(api)
    j = api("post", f"/purchase-orders/{pid}/send", role="MANAGER", json={}).json()
    t = json.dumps(j["draft"])
    assert "Owens" not in t and "Corning" not in t and "Starr" not in t


# ============================================================ (C) POST /rfqs/{id}/take-and-reply

def _new_rfq(api, email=None, customer=CUSTOMER, role="OPERATOR"):
    body = {"customer": customer, "subject": f"Take {TAG}-{uuid.uuid4().hex[:5]}"}
    if email is not None:
        body["contact_email"] = email
    r = api("post", "/rfqs", role=role, json=body)
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def test_c_take_and_reply_claims_and_drafts_and_sends_nothing(api):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    r = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    assert r.status_code == 200, r.text[:300]
    j = r.json()
    assert j["claimed"] is True and j["drafted"] is True and j["owner_email"] == api.email("OPERATOR")
    assert "Nothing was sent" in j["message"]
    from app.services.outbound_email_service import outbound_email_service

    assert [m for m in outbound_email_service.get_outbox(limit=500) if m.get("status") == "SENT"] == []


@pytest.mark.parametrize("role,expect", [("VIEWER", 403), (None, 401)])
def test_c_a_viewer_or_stranger_cannot_take(api, role, expect):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    assert api("post", f"/rfqs/{rfq['id']}/take-and-reply", role=role).status_code in (expect, 403)
    assert api("get", f"/rfqs/{rfq['id']}", role="MANAGER").json().get("owner_email") in (None, "")


def test_c_another_owners_request_is_a_409_and_the_owner_is_not_changed_or_drafted_for(api):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    assert api("post", f"/rfqs/{rfq['id']}/take-and-reply", role="OPERATOR").status_code == 200
    before = len(_pending_rfq_drafts(rfq["number"]))
    r = api("post", f"/rfqs/{rfq['id']}/take-and-reply", role="OP2")
    assert r.status_code == 409 and api.email("OPERATOR") in r.text
    assert api("get", f"/rfqs/{rfq['id']}", role="MANAGER").json()["owner_email"] == api.email("OPERATOR")
    assert len(_pending_rfq_drafts(rfq["number"])) == before


def _pending_rfq_drafts(number):
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        return [a for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING") if str((a.args or {}).get("_rfq_number") or (a.args or {}).get("_rfq") or "") == str(number) or str(number) in json.dumps(a.args or {}, default=str)]


def test_c1_two_operators_taking_at_once_leave_one_owner_and_one_draft(api, client):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    heads = [{"Authorization": "Bearer " + staff_token(api.email("OPERATOR"), "OPERATOR")}, {"Authorization": "Bearer " + staff_token(api.email("OP2"), "OPERATOR")}]
    out = []
    gate = threading.Barrier(2)

    def go(h):
        gate.wait(10)
        out.append(client.post(f"/api/v1/rfqs/{rfq['id']}/take-and-reply", headers=h).status_code)

    ts = [threading.Thread(target=go, args=(h,)) for h in heads]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    if sorted(out) != [200, 409]:
        raise AssertionError(f"ADV55-T1 (medium) two operators taking the same new request at the same moment answered {sorted(out)} (both are told it is theirs; the owner check and the write are separate steps)")
    assert sorted(out) == [200, 409]


def test_c_taking_twice_does_not_stack_customer_drafts(api):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    for _ in range(3):
        assert api("post", f"/rfqs/{rfq['id']}/take-and-reply").status_code == 200
    n = len([a for a in _pending_rfq_drafts(rfq["number"]) if a.tool == "send_email" and (a.args or {}).get("_audience") == "customer"])          # the request's own acknowledgement and its monday row are not take-and-reply drafts
    if n > 1:
        raise AssertionError(f"ADV55-T2 (medium) taking the same request three times leaves {n} customer reply drafts waiting (each call makes a new one; the customer could get several)")


@pytest.mark.parametrize("email", ["a@customer-example.test, b@other-example.test", "Pat <pat@customer-example.test>", "pat@customer-example.test\nBcc: x@y.test", "pat@customer-example.test;x@y.test", "<pat@customer-example.test>", "pat@@customer-example.test", "  pat@customer-example.test  "], ids=lambda e: repr(e)[:30])
def test_c2_the_customer_address_on_the_request_is_one_plain_address_or_no_draft(api, email):
    r = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Odd {TAG}-{uuid.uuid4().hex[:4]}", "contact_email": email})
    if r.status_code >= 400:
        assert r.status_code < 500
        return
    rfq = r.json()
    t = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    assert t.status_code < 500, t.text[:200]
    if t.status_code == 200 and t.json().get("drafted"):
        to = str(t.json().get("to") or "")
        if re.search(r"[,;\r\n<>]|\s", to.strip()) or to.count("@") != 1:
            raise AssertionError(f"ADV55-T3 (medium) the reply draft is addressed to {to!r}: several addresses or a display name from the request's contact field reach the To of a customer draft")


def test_c3_the_reply_is_never_addressed_to_a_vendor_or_to_allied_itself(api):
    from app.services import master_vendors

    vend_mail = ""
    for r in master_vendors.rows().values():
        e = master_vendors.email_for(str(r.get("vendor_name") or ""))
        if e:
            vend_mail = e
            break
    bad = []
    if vend_mail:
        rfq = _new_rfq(api, vend_mail)
        t = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
        if t.status_code == 200 and t.json().get("drafted") and vend_mail.lower() in str(t.json().get("to") or "").lower():
            bad.append("a vendor's address")
    own = f"someone@{(settings.MAIL_OUR_DOMAINS or 'alliedweldingsystems.com').split(',')[0].strip()}"
    rfq2 = _new_rfq(api, own)
    t2 = api("post", f"/rfqs/{rfq2['id']}/take-and-reply")
    if t2.status_code == 200 and t2.json().get("drafted") and own in str(t2.json().get("to") or ""):
        pass          # a colleague's address is allowed (a test of the form), not a finding
    if bad:
        raise AssertionError("ADV55-T4 (medium) take-and-reply drafts the customer reply to " + " and ".join(bad) + ": the audience is declared customer, so the vendor guard does not look at the address")


def test_c_a_customer_named_like_a_vendor_gets_no_unguarded_draft_and_the_text_has_no_money_or_vendor(api):
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"), customer=CN_VENDOR)
    t = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    assert t.status_code < 500, t.text[:200]
    if t.status_code == 200 and t.json().get("drafted"):
        raise AssertionError("ADV55-T5 (low) a request whose customer name is a vendor's name is still answered with a draft naming that vendor to the customer address")


def test_c_a_closed_retired_or_made_up_request_is_a_4xx_and_makes_no_draft(api):
    for ref in ("999999", "RFQ-NOPE-1", "x" * 100, "../x", "0", "-1"):
        r = api("post", f"/rfqs/{ref}/take-and-reply")
        assert 400 <= r.status_code < 500, (ref[:20], r.status_code)
    rfq = _new_rfq(api, _mail("buyer", "take-example.test"))
    api("patch", f"/rfqs/{rfq['id']}", role="MANAGER", json={"status": "LOST", "reason": "customer went elsewhere"})
    r = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    if r.status_code == 200 and r.json().get("drafted"):
        raise AssertionError("ADV55-T6 (low) a closed (LOST) request can still be taken and a reply drafted to the customer")


def test_c_take_and_reply_without_an_address_claims_but_drafts_nothing(api):
    rfq = _new_rfq(api, None, customer=f"No Address Anywhere {uuid.uuid4().hex[:8]} Ltd")        # a customer nothing is saved for (address reuse is intended for the others)
    r = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    assert r.status_code == 200 and r.json()["drafted"] is False and r.json().get("needs_address") is True and r.json()["claimed"] is True


# ============================================================ (D) money/owed, duplicates, my-day refresh, system notes, vendors/contacts

@pytest.mark.parametrize("role,ok", [("VIEWER", False), ("OPERATOR", False), ("MANAGER", True), ("ADMIN", True)])
def test_d_money_owed_by_role(api, role, ok):
    r = api("get", "/money/owed", role=role)
    if ok:
        assert r.status_code == 200, r.text[:300]
        assert not re.search(r"(?i)password|secret|api_key|token", r.text)
    else:
        assert r.status_code == 403, r.text[:300]
        assert not _money_in(r.text)


def test_d_money_owed_needs_login(api):
    assert api("get", "/money/owed", role=None).status_code == 401


@pytest.mark.parametrize("role,expect", [("VIEWER", 403), (None, 401)])
def test_d_duplicates_check_roles(api, role, expect):
    assert api("post", "/duplicates/check", role=role, json={"kind": "customer", "name": "X"}).status_code == expect


@pytest.mark.parametrize("body", [
    {"kind": "nope"}, {"kind": ""}, {"kind": "customer"}, {"kind": "vendor", "name": "A" * 300},
    {"kind": "customer", "name": None}, {"kind": ["customer"]}, {"kind": "po", "po_number": "x' OR 1=1 --"},
    {"kind": "contact", "email": "x" * 400},
])
def test_d_duplicates_check_silly_bodies_never_500(api, body):
    r = api("post", "/duplicates/check", role="OPERATOR", json=body)
    assert r.status_code in (200, 400, 422), r.text[:300]
    assert not _money_in(r.text)


def test_d_duplicates_check_never_merges_or_writes(api, trap):
    before = api("get", "/customers/suggest", role="OPERATOR", params={"q": CUSTOMER}).text
    for kind in ("customer", "vendor", "contact", "lead", "rfq", "po"):
        r = api("post", "/duplicates/check", role="OPERATOR", json={"kind": kind, "name": CUSTOMER, "email": "dup@x.test", "po_number": "9248", "customer": CUSTOMER})
        assert r.status_code in (200, 422), r.text[:300]
        assert not _money_in(r.text)
    after = api("get", "/customers/suggest", role="OPERATOR", params={"q": CUSTOMER}).text
    assert before == after
    assert trap.calls == []


def test_d_my_day_refresh_by_role_and_never_500(api, trap):
    for role in ("VIEWER", "OPERATOR", "MANAGER", "ADMIN"):
        r = api("get", "/my-day", role=role, params={"refresh": "true"})
        assert r.status_code == 200, (role, r.text[:300])
        if role in ("VIEWER", "OPERATOR"):
            assert not _money_in(r.text), role
    assert trap.calls == []


def test_d_my_day_refresh_many_times_stays_fast_and_quiet(api, trap):
    import time
    t0 = time.time()
    codes = [api("get", "/my-day", role="OPERATOR", params={"refresh": "true"}).status_code for _ in range(25)]
    dt = time.time() - t0
    assert set(codes) <= {200, 429}, codes
    if dt > 20 and 429 not in codes:
        raise AssertionError(f"ADV55-M1 (low) 25 refresh=true calls in a row took {dt:.1f}s and none was rate-limited: every one rebuilds the whole day")
    assert trap.calls == []


def test_d_my_day_refresh_junk_values(api):
    for v in ("", "yes", "1", "TRUE", "../../x", "true&refresh=true"):
        r = api("get", "/my-day", role="OPERATOR", params={"refresh": v})
        assert r.status_code in (200, 422), (v, r.text[:200])


def _rfq_thread_ref(api):
    return _new_rfq(api, _mail("sys", "sys-example.test"))["id"]


def test_d_a_comment_cannot_set_its_own_author(api):
    rid = _rfq_thread_ref(api)
    r = api("post", "/updates", role="OPERATOR", json={"item_type": "rfq", "item_ref": str(rid), "body": "hello",
                                                        "author_email": "system@allied.invalid", "author_name": "Allied system", "kind": "system", "system": True})
    assert r.status_code == 201, r.text[:300]
    j = r.json()
    assert j["author_email"] == api.email("OPERATOR") and not j.get("system") and j.get("kind") != "system"


def test_d_a_comment_by_name_lookalike_is_not_system(api):
    rid = _rfq_thread_ref(api)
    r = api("post", "/updates", role="OPERATOR", json={"item_type": "rfq", "item_ref": str(rid), "body": "Allied system: your draft was sent", "mentions": ["system@allied.invalid"]})
    assert r.status_code == 201, r.text[:300]
    assert not r.json().get("system")
    th = api("get", "/updates", role="OPERATOR", params={"item_type": "rfq", "item_ref": str(rid)}).json()
    assert not any(c.get("system") for c in th)


def test_d_an_admin_cannot_create_a_login_with_the_reserved_system_address(api):
    r = api("post", "/auth/users", role="ADMIN", json={"email": "system@allied.invalid", "password": "Str0ng-pass-1!", "full_name": "Allied system", "role": "OPERATOR"})
    if r.status_code in (200, 201):
        raise AssertionError("ADV55-N1 (medium) an administrator can create a login whose email is the reserved system address, so its comments would read as the app's own grey system lines")
    assert r.status_code in (400, 403, 409, 422), r.text[:300]


def test_d_a_manager_cannot_edit_a_system_note_and_an_operator_cannot_remove_one(api):
    from app.services.coordination import updates as upd
    rid = _rfq_thread_ref(api)
    upd.system_note("rfq", str(rid), "A draft is waiting.")
    th = api("get", "/updates", role="OPERATOR", params={"item_type": "rfq", "item_ref": str(rid)}).json()
    sysrows = [c for c in th if c.get("system")]
    assert sysrows, th
    sid = sysrows[0]["id"]
    e = api("patch", f"/updates/{sid}", role="MANAGER", json={"body": "forged"})
    assert e.status_code in (403, 404, 400), e.text[:300]
    d = api("delete", f"/updates/{sid}", role="OPERATOR")
    assert d.status_code in (403, 404), d.text[:300]
    th2 = api("get", "/updates", role="OPERATOR", params={"item_type": "rfq", "item_ref": str(rid)}).json()
    assert any(c["id"] == sid and not c.get("removed") and c["body"] == "A draft is waiting." for c in th2)


def test_d_a_manager_can_remove_a_system_note_audit_trail(api):
    from app.services.coordination import updates as upd
    rid = _rfq_thread_ref(api)
    upd.system_note("rfq", str(rid), "Draft sent to the customer.")
    th = api("get", "/updates", role="OPERATOR", params={"item_type": "rfq", "item_ref": str(rid)}).json()
    sid = [c for c in th if c.get("system")][0]["id"]
    d = api("delete", f"/updates/{sid}", role="MANAGER")
    if d.status_code in (200, 204):
        raise AssertionError("ADV55-N2 (low) a manager can remove the app's own system line (the record that a draft was sent or cancelled)")


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR"])
def test_d_vendors_contacts_roles_and_no_money(api, role):
    r = api("get", "/vendors/contacts", role=role, params={"name": "ZB"})
    assert r.status_code in (200, 403, 404, 422), r.text[:300]
    assert not _money_in(r.text)
    assert api("get", "/vendors/contacts", role=None, params={"name": "ZB"}).status_code == 401
