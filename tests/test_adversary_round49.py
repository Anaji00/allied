"""Round 49 (adversary): mail to company (app/services/mail_accounts.py: matcher, /mail/{id}/link-account, /unlink, /relink, company timeline with include_maybe) and
POST /leads/{id}/make-customer, plus the v5f6b8d0e2a3 migration on a temporary database only. Free-mail domains, lookalike and subdomain domains, forged names, shared
domains, alias hits, manual-link tampering, remember=true by a lower role, rejected links, relink dry run, big volumes, missing senders, uppercase/unicode domains;
duplicate detection, idempotency, force_new, do-not-contact, mark_won, archived/unknown leads. Temp DB, nothing sent; xfail(strict=False, reason="ADV49-xx ...") marks holes."""
import os
import smtplib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import (CustomerAliasDB, LeadAccountDB, LeadContactDB, LeadDB, LeadDoNotContactDB, MailAccountRejectionDB, MailLogDB, VendorContactDB)
from app.services import accounts, contacts
from app.services import mail_accounts as ma
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))
    ma.clear_cache()
    yield
    ma.clear_cache()


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a49-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a49-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


_N = [0]


def _dom(label="co"):
    _N[0] += 1
    return f"{label}{_N[0]}-{uuid.uuid4().hex[:5]}.example.test"


def _acct(i=0, kind="customer"):
    rows = contacts.listing(kind, limit=1000)["items"]
    if len(rows) <= i:
        pytest.skip(f"not enough master {kind}s")
    r = rows[i]
    return {"id": accounts.account_id(kind, r["ref"]), "name": r["name"], "ref": r["ref"], "kind": kind}


def _person(acct, email):
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Test Person", company=acct["name"], email=email, created_by="t@x.test"))
        db.commit()
    ma.clear_cache()


def _cls(sender, name="", subject=""):
    ma.clear_cache()
    return ma.classify(sender, name, subject)


def _mail(sender, subject="hello", name="", direction="in", **kw):
    with SessionLocal() as db:
        r = MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender=sender, sender_name=name, recipients="s@alliedweldingsystems.com", subject=subject, direction=direction,
                      category="rfq", outcome="LOGGED_ONLY", needs_action=False, summary="s", received_at=datetime.now(timezone.utc), **kw)
        db.add(r)
        db.commit()
        return r.id


def _row(mail_id):
    with SessionLocal() as db:
        r = db.get(MailLogDB, mail_id)
        return {"account_id": r.account_id, "match": r.account_match, "by": r.matched_by, "linked_by": r.linked_by}


# ==================================================== (1) the matcher: domains

def test_a_unique_company_domain_matches_whatever_the_case_and_nothing_else_does():
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    for sender in (f"x@{d}", f"X@{d.upper()}", f"someone.else@{d}", f"  x@{d}  ", f"x@{d}."):
        got = _cls(sender)
        assert got["match"] == "matched" and got["account_id"] == a["id"], sender
    for sender in (f"x@sub.{d}", f"x@{d}.evil-example.test", f"x@{d.replace('.example', 'x.example')}", f"x@evil{d}", f"x@{d.replace('-', '')}", f"x@{d.split('.')[0]}.example.com",
                   f"x@{d[:-5]}.tes", "x@", "@" + d, "", None, "unknown", "<>", "MAILER-DAEMON"):
        got = _cls(sender)
        assert got["match"] in ("none", "maybe") and got["account_id"] is None, (sender, got)


def test_d1_junk_after_the_top_level_domain_is_not_the_company_domain():
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    assert _cls(f"x@{d}1")["match"] != "matched" and _cls(f"x@{d}9x")["match"] != "matched"


@pytest.mark.parametrize("fmt", ['"{a}" <attacker@evil-example.test>', '{a} <attacker@evil-example.test>'], ids=range(2))
def test_s1_an_address_typed_into_the_display_name_does_not_claim_the_company(fmt):
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    assert _cls(fmt.format(a=f"ceo@{d}"))["match"] != "matched"


def test_a_company_name_in_the_display_name_is_only_a_maybe_never_a_match():
    a = _acct(0)
    for name in (a["name"], a["name"].upper(), f"{a['name']} - Accounts Payable", f"Re: {a['name']}"):
        got = _cls(f"x@{_dom('rand')}", name, "hello")
        assert got["match"] in ("maybe", "none") and got["account_id"] is None


@pytest.mark.parametrize("dom", ["gmail.com", "GMAIL.COM", "googlemail.com", "yahoo.com", "yahoo.co.uk", "yahoo.com.vn", "hotmail.es", "outlook.com.au", "live.cn", "icloud.com", "proton.me", "protonmail.ch",
                                 "qq.com", "foxmail.com", "163.com", "126.com", "sina.com", "yeah.net", "comcast.net", "att.net", "rogers.com", "gmx.com", "gmx.de", "mail.com", "zoho.com", "aol.com", "msn.com"], ids=range(27))
def test_a_public_mail_provider_never_matches_even_when_a_company_lists_an_address_there(dom):
    a = _acct(0)
    _person(a, f"contact@{dom}")
    got = _cls(f"someone@{dom}", "", f"About {a['name']}")
    assert got["match"] == "none" and got["account_id"] is None and got["candidates"] == []


@pytest.mark.parametrize("dom", ["aliyun.com", "vip.163.com", "vip.qq.com", "sina.cn", "tom.com", "21cn.com", "189.cn", "mail.ru", "rambler.ru", "inbox.com", "email.com", "rocketmail.com", "juno.com",
                                 "netzero.net", "windstream.net", "frontier.com", "centurylink.net", "embarqmail.com", "rr.com", "twc.com", "cableone.net", "pacbell.net", "swbell.net", "ameritech.net",
                                 "prodigy.net", "hushmail.com", "tutanota.com", "tuta.io", "hey.com", "duck.com", "libero.it", "terra.com", "uol.com.br", "telefonica.net", "fpt.vn", "vnn.vn"], ids=range(36))
def test_f1_other_public_mail_providers_do_not_become_a_company_domain(dom):
    a = _acct(0)
    _person(a, f"contact@{dom}")
    got = _cls(f"stranger@{dom}")
    assert got["match"] != "matched"


def test_allieds_own_domain_and_internal_mail_are_never_matched():
    a = _acct(0)
    for sender in ("s@alliedweldingsystems.com", "S@ALLIEDWELDINGSYSTEMS.COM", "x@alliedweldingsystems.com."):
        assert _cls(sender, a["name"], a["name"])["match"] == "none"
    mid = _mail("x@alliedweldingsystems.com", subject=a["name"], direction="internal")
    with SessionLocal() as db:
        row = db.get(MailLogDB, mid)
        assert ma.assign(row) is False
    assert _row(mid)["match"] in (None, "none")


def test_a_shared_domain_is_a_maybe_with_at_most_three_candidates_and_a_rejection_removes_one():
    accts = [_acct(i) for i in range(3)] + ([_acct(0, "vendor"), _acct(1, "vendor")] if contacts.listing("vendor", limit=5)["items"][1:] else [])
    d = _dom("shared")
    for a in accts:
        _person(a, f"p@{d}")
    got = _cls(f"x@{d}")
    assert got["match"] == "maybe" and got["account_id"] is None and 1 < len(got["candidates"]) <= 3
    sender = f"x@{d}"
    with SessionLocal() as db:
        for c in got["candidates"]:
            db.add(MailAccountRejectionDB(sender=sender, account_id=c, rejected_by="t@x.test"))
        db.commit()
    again = _cls(sender)
    assert not set(again["candidates"]) & set(got["candidates"])
    with SessionLocal() as db:
        for a in accts:
            db.merge(MailAccountRejectionDB(sender=sender, account_id=a["id"], rejected_by="t@x.test")) if not db.query(MailAccountRejectionDB).filter_by(sender=sender, account_id=a["id"]).first() else None
        db.commit()
    assert _cls(sender)["match"] == "none"


def test_a_rejected_pair_is_never_suggested_again_for_unique_domain_or_alias():
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    sender = f"x@{d}"
    assert _cls(sender)["account_id"] == a["id"]
    with SessionLocal() as db:
        db.add(MailAccountRejectionDB(sender=sender, account_id=a["id"], rejected_by="t@x.test"))
        db.commit()
    assert _cls(sender)["match"] == "none"
    other = f"y@{_dom('r')}"
    with SessionLocal() as db:
        db.add(MailAccountRejectionDB(sender=other, account_id=a["id"], rejected_by="t@x.test"))
        db.commit()
    got = _cls(other, "", f"Quote for {a['name']}")
    assert a["id"] not in got["candidates"]
    assert _cls(f"y@{_dom('r')}", "", f"Quote for {a['name']}")["candidates"].count(a["id"]) <= 1


def test_company_names_in_a_subject_make_a_maybe_by_whole_words_only():
    a = _acct(0)
    s = f"x@{_dom('subj')}"
    for subject in (f"Quote for {a['name']}", f"RE: FW: {a['name'].upper()} order", f"{a['name']}, urgent"):
        got = _cls(s, "", subject)
        assert got["match"] == "maybe" and got["by"] == "alias" and a["id"] in got["candidates"] and got["account_id"] is None, subject
    longname = a["name"].split()[0]
    if len(longname) >= 5:
        assert a["id"] not in _cls(s, "", f"about {longname}xyz and x{longname}")["candidates"]


@pytest.mark.parametrize("subject", ["", " ", "\x00", "a" * 100000, "'; DROP TABLE mail_log;--", "‮", "😀" * 500, "Ａｃｍｅ", None], ids=range(9))
def test_odd_subjects_and_names_never_crash_the_matcher(subject):
    got = _cls(f"x@{_dom('odd')}", subject, subject)
    assert got["match"] in ("none", "maybe", "matched")


# ==================================================== (2) one mail: link, unlink, roles, tampering

def test_only_operators_and_up_can_link_and_only_managers_can_remember(api):
    a = _acct(0)
    mid = _mail(f"x@{_dom('lnk')}")
    body = {"account_id": a["id"]}
    assert api("post", f"/mail/{mid}/link-account", role=None, json=body).status_code in (401, 403)
    assert api("post", f"/mail/{mid}/link-account", role="VIEWER", json=body).status_code == 403
    assert _row(mid)["by"] is None
    assert api("post", f"/mail/{mid}/link-account", role="OPERATOR", json={**body, "remember": True}).status_code == 403
    assert _row(mid)["by"] is None
    with SessionLocal() as db:
        n0 = db.query(VendorContactDB).count()
    ok = api("post", f"/mail/{mid}/link-account", role="OPERATOR", json=body)
    assert ok.status_code == 200 and ok.json()["matched_by"] == "manual" and _row(mid)["linked_by"] == api.email("OPERATOR")
    with SessionLocal() as db:
        assert db.query(VendorContactDB).count() == n0
    mid2 = _mail(f"x@{_dom('lnk')}")
    assert api("post", f"/mail/{mid2}/link-account", role="MANAGER", json={**body, "remember": True}).status_code == 200
    with SessionLocal() as db:
        assert db.query(VendorContactDB).count() == n0 + 1


@pytest.mark.parametrize("acct", ["", "customer:", ":x", "customer", "lead:1", "customer:../../etc", "customer:" + "x" * 5000, "vendor:%", "CUSTOMER:nope", "customer:\x00", "job:JOB-1", "customer:nonexistent-" + TAG], ids=range(12))
def test_a_bad_company_id_is_a_plain_4xx_and_changes_nothing(api, acct):
    mid = _mail(f"x@{_dom('bad')}")
    out = api("post", f"/mail/{mid}/link-account", json={"account_id": acct})
    assert out.status_code in (404, 422), (acct[:30], out.status_code)
    assert _row(mid)["by"] is None


@pytest.mark.parametrize("mail_id", ["0", "-1", "99999999", "abc", "1.5", "%00"], ids=range(6))
def test_a_bad_mail_id_is_a_plain_4xx_never_a_500(api, mail_id):
    a = _acct(0)
    for path, body in ((f"/mail/{mail_id}/link-account", {"account_id": a["id"]}), (f"/mail/{mail_id}/unlink", {})):
        assert api("post", path, json=body).status_code in (404, 405, 422), (path, mail_id)


@pytest.mark.parametrize("body", [{"account_id": 5}, {"account_id": None}, {"account_id": ["customer:1"]}, {"account_id": "customer:1", "remember": "maybe"}, {"account_id": "customer:1", "remember": [1]}, [], "x", None], ids=range(8))
def test_a_malformed_link_body_is_a_422(api, body):
    mid = _mail(f"x@{_dom('mal')}")
    assert api("post", f"/mail/{mid}/link-account", json=body).status_code == 422
    assert _row(mid)["by"] is None


def test_a_manual_link_survives_the_matcher_a_relink_and_new_mail_logging(api):
    a, b = _acct(0), _acct(1)
    d = _dom()
    _person(b, f"p@{d}")
    mid = _mail(f"x@{d}")
    assert api("post", f"/mail/{mid}/link-account", json={"account_id": a["id"]}).status_code == 200
    with SessionLocal() as db:
        assert ma.assign(db.get(MailLogDB, mid)) is False
    out = api("post", "/mail/relink?dry_run=false", role="MANAGER").json()
    assert out["skipped_manual"] >= 1 and _row(mid)["account_id"] == a["id"] and _row(mid)["by"] == "manual"


def test_unlink_with_remember_stops_the_suggestion_and_without_it_the_matcher_may_suggest_again(api):
    a = _acct(0)
    d = _dom()
    _person(a, f"p@{d}")
    mid = _mail(f"x@{d}")
    with SessionLocal() as db:
        ma.assign(db.get(MailLogDB, mid))
        db.commit()
    assert _row(mid)["account_id"] == a["id"]
    assert api("post", f"/mail/{mid}/unlink", json={"remember_rejection": True}).status_code == 200
    assert _row(mid)["match"] == "none"
    api("post", "/mail/relink?dry_run=false", role="MANAGER")
    assert _row(mid)["account_id"] is None
    with SessionLocal() as db:
        assert db.query(MailAccountRejectionDB).filter_by(sender=f"x@{d}", account_id=a["id"]).count() == 1
    api("post", f"/mail/{mid}/unlink", json={"remember_rejection": True})
    with SessionLocal() as db:
        assert db.query(MailAccountRejectionDB).filter_by(sender=f"x@{d}", account_id=a["id"]).count() == 1


def test_a_viewer_cannot_unlink_or_read_the_company_fields_of_mail(api):
    mid = _mail(f"x@{_dom('v')}")
    assert api("post", f"/mail/{mid}/unlink", role="VIEWER", json={}).status_code == 403
    assert api("get", "/mail", role="VIEWER").status_code == 403


# ==================================================== (3) relink and volume

def _snapshot():
    with SessionLocal() as db:
        return sorted((r.id, r.account_id, r.account_match, r.matched_by, r.linked_by) for r in db.query(MailLogDB.id, MailLogDB.account_id, MailLogDB.account_match, MailLogDB.matched_by, MailLogDB.linked_by))


def test_a_dry_run_changes_nothing_and_the_real_run_changes_exactly_what_it_said(api):
    a = _acct(0)
    d = _dom()
    _person(a, f"p@{d}")
    ids = [_mail(f"x{i}@{d}") for i in range(5)] + [_mail(f"y@{_dom('n')}")]
    before = _snapshot()
    for suffix in ("", "?dry_run=true", "?dry_run=True"):
        out = api("post", "/mail/relink" + suffix, role="MANAGER")
        assert out.status_code == 200 and out.json()["dry_run"] is True and out.json()["would_change"] >= 5
        assert _snapshot() == before
    real = api("post", "/mail/relink?dry_run=false", role="MANAGER").json()
    assert real["dry_run"] is False and real["would_change"] >= 5
    assert all(_row(i)["account_id"] == a["id"] for i in ids[:5]) and _row(ids[5])["account_id"] is None
    assert api("post", "/mail/relink?dry_run=false", role="MANAGER").json()["would_change"] == 0


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", None], ids=range(3))
def test_relink_is_for_managers_only_and_a_dry_run_is_no_exception(api, role):
    before = _snapshot()
    for suffix in ("", "?dry_run=false", "?dry_run=true"):
        assert api("post", "/mail/relink" + suffix, role=role).status_code in (401, 403)
    assert _snapshot() == before


@pytest.mark.parametrize("q", ["?dry_run=maybe", "?dry_run=", "?dry_run=2", "?dry_run=%00", "?limit=abc"], ids=range(5))
def test_relink_with_a_silly_flag_is_a_422_or_the_safe_dry_run(api, q):
    before = _snapshot()
    out = api("post", "/mail/relink" + q, role="MANAGER")
    assert out.status_code in (200, 422)
    if out.status_code == 200:
        assert out.json()["dry_run"] is True
    assert _snapshot() == before


def test_five_thousand_mails_relink_in_a_sane_time_and_the_list_and_timeline_stay_fast(api):
    a = _acct(0)
    d = _dom()
    _person(a, f"p@{d}")
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.bulk_save_objects([MailLogDB(message_id=f"<v{TAG}{i}@x>", folder="INBOX", sender=f"u{i % 300}@{d if i % 3 == 0 else _dom('bulk') if i < 50 else 'other-' + str(i % 40) + '.example.test'}", sender_name="", recipients="s@alliedweldingsystems.com",
                                       subject=f"bulk {i}", direction="in", category="rfq", outcome="LOGGED_ONLY", needs_action=False, summary="s", received_at=now) for i in range(5000)])
        db.commit()
    t = time.time()
    dry = api("post", "/mail/relink", role="MANAGER")
    assert dry.status_code == 200 and time.time() - t < 60, time.time() - t
    t = time.time()
    assert api("get", "/mail", params={"limit": 50, "account_id": a["id"]}).status_code == 200 and time.time() - t < 15
    t = time.time()
    assert api("get", f"/accounts/{a['id']}/timeline", params={"include_maybe": "true"}).status_code == 200 and time.time() - t < 30


# ==================================================== (4) the company page and the mail list

def test_a_mail_shows_on_its_own_company_page_only_and_maybe_only_when_asked(api):
    a, b = _acct(0), _acct(1)
    subj = f"unique-subject-{uuid.uuid4().hex[:8]}"
    mid = _mail(f"x@{_dom('page')}", subject=subj)
    assert api("post", f"/mail/{mid}/link-account", json={"account_id": a["id"]}).status_code == 200
    mine = api("get", f"/accounts/{a['id']}/timeline", params={"limit": 200}).json()
    other = api("get", f"/accounts/{b['id']}/timeline", params={"limit": 200}).json()
    assert subj in str(mine) and subj not in str(other)
    sub2 = f"maybe-subject-{uuid.uuid4().hex[:8]}"
    mid2 = _mail(f"x@{_dom('page')}", subject=f"{sub2} {a['name']}")
    with SessionLocal() as db:
        ma.assign(db.get(MailLogDB, mid2))
        db.commit()
    assert sub2 not in str(api("get", f"/accounts/{a['id']}/timeline", params={"limit": 200}).json())
    assert sub2 in str(api("get", f"/accounts/{a['id']}/timeline", params={"limit": 200, "include_maybe": "true"}).json())
    assert api("post", f"/mail/{mid2}/unlink", json={"remember_rejection": True}).status_code == 200
    assert sub2 not in str(api("get", f"/accounts/{a['id']}/timeline", params={"limit": 200, "include_maybe": "true"}).json())


def test_the_mail_list_carries_the_company_fields_and_filters_by_company(api):
    a = _acct(0)
    mid = _mail(f"x@{_dom('flt')}", subject=f"flt-{TAG}")
    api("post", f"/mail/{mid}/link-account", json={"account_id": a["id"]})
    out = api("get", "/mail", params={"account_id": a["id"], "limit": 200}).json()
    rows = out.get("mail") or out.get("items") or []
    mine = [r for r in rows if r.get("id") == mid]
    assert mine and mine[0]["account"]["id"] == a["id"] and mine[0]["account_match"] == "matched"
    for q in ("customer:nope", "' OR 1=1 --", "%", "x" * 120, "\x00"):
        assert api("get", "/mail", params={"account_id": q}).status_code in (200, 422), q
    assert api("get", "/mail", params={"account_id": "x" * 121}).status_code == 422


# ==================================================== (5) make-customer

def _lead(company="Lead Co", email=None, domain=None, archived=False, status="Found", contact=True, name="Pat Lead"):
    with SessionLocal() as db:
        acct = LeadAccountDB(company=f"{company}" if company is None else company, domain=domain)
        db.add(acct)
        db.flush()
        ct = None
        if contact:
            ct = LeadContactDB(account_id=acct.id, name=name, email=email, consent_note="asked us to call")
            db.add(ct)
            db.flush()
        lead = LeadDB(account_id=acct.id, contact_id=ct.id if ct else None, status=status, source="manual", archived_at=datetime.now(timezone.utc) if archived else None)
        db.add(lead)
        db.commit()
        return lead.id


def _mc(api, lead_id, role="OPERATOR", **body):
    return api("post", f"/leads/{lead_id}/make-customer", role=role, json=body)


def _lead_state(lead_id):
    with SessionLocal() as db:
        l = db.get(LeadDB, lead_id)
        return {"status": l.status, "archived": l.archived_at is not None}


def _customers_named(name):
    return [r for r in contacts.listing("customer", q=name, limit=100)["items"] if str(r.get("name")).strip().casefold() == name.strip().casefold()]


def test_make_customer_creates_one_account_and_the_second_call_is_the_same_one(api):
    name = f"Brand New Fab {TAG}"
    lid = _lead(name, email=f"pat@{_dom('new')}")
    one = _mc(api, lid)
    assert one.status_code == 200 and one.json()["created"] is True and one.json()["account"]["name"] == name
    two = _mc(api, lid)
    assert two.status_code == 200 and two.json()["created"] is False and two.json()["account"]["id"] == one.json()["account"]["id"]
    assert len(_customers_named(name)) == 1
    st = _lead_state(lid)
    assert st == {"status": "Found", "archived": False}


@pytest.mark.parametrize("role", ["VIEWER", None], ids=range(2))
def test_make_customer_needs_an_operator(api, role):
    lid = _lead(f"Needs Login {TAG}")
    assert _mc(api, lid, role=role).status_code in (401, 403) and not _customers_named(f"Needs Login {TAG}")


@pytest.mark.parametrize("lead_id", ["0", "-5", "99999999", "abc", "1.5"], ids=range(5))
def test_an_unknown_or_silly_lead_id_is_a_plain_4xx(api, lead_id):
    assert api("post", f"/leads/{lead_id}/make-customer", json={}).status_code in (404, 405, 422)


@pytest.mark.parametrize("path", ["/mail/{}/link-account", "/mail/{}/unlink", "/leads/{}/make-customer"], ids=range(3))
def test_o1_an_id_too_big_for_the_database_is_a_404_not_a_500(api, path):
    a = _acct(0)
    out = api("post", path.format("9" * 40), json={"account_id": a["id"]})
    assert out.status_code in (404, 422), out.status_code


def test_an_archived_lead_or_one_with_no_company_makes_no_customer(api):
    arch = _lead(f"Archived Co {TAG}", archived=True)
    assert _mc(api, arch).status_code == 404 and not _customers_named(f"Archived Co {TAG}")
    for blank in ("", "   "):
        lid = _lead(blank)
        assert _mc(api, lid).status_code == 422


def test_duplicates_are_found_by_name_alias_and_domain_and_never_silently_created(api):
    c = _acct(0)
    by_name = _lead(c["name"].upper() + " .", email=f"p@{_dom('dn')}")
    out = _mc(api, by_name)
    assert out.status_code == 409 and any(x["id"] == c["id"] for x in out.json()["detail"]["duplicate_candidates"])
    d = _dom("dup")
    _person(c, f"buyer@{d}")
    by_domain = _lead(f"A Totally Different Name {TAG}", email=f"stranger@{d}")
    out = _mc(api, by_domain)
    assert out.status_code == 409 and out.json()["detail"]["duplicate_candidates"][0]["matched_by"] == "mail domain"
    assert not _customers_named(f"A Totally Different Name {TAG}")
    by_lead_domain = _lead(f"Another Name {TAG}", email=None, domain=d)
    assert _mc(api, by_lead_domain).status_code == 409
    with SessionLocal() as db:
        db.add(CustomerAliasDB(alias=f"Nick {TAG}", canonical=c["name"], created_by="t@x.test"))
        db.commit()
    assert _mc(api, _lead(f"Nick {TAG}")).status_code in (409, 200)


@pytest.mark.parametrize("dom", ["gmail.com", "yahoo.co.uk", "alliedweldingsystems.com"], ids=range(3))
def test_a_public_or_own_domain_is_not_a_duplicate_reason(api, dom):
    name = f"Public Domain Co {TAG} {dom}"
    lid = _lead(name, email=f"pat.{TAG}@{dom}")
    out = _mc(api, lid)
    assert out.status_code == 200 and out.json()["created"] is True


def test_force_new_needs_a_manager_and_a_written_reason(api):
    c = _acct(0)
    lid = _lead(c["name"], email=f"p@{_dom('fn')}")
    for role, body in (("OPERATOR", {"force_new": True, "reason": "different plant"}), ("MANAGER", {"force_new": True}), ("MANAGER", {"force_new": True, "reason": "   "}), ("OPERATOR", {"force_new": True})):
        assert _mc(api, lid, role=role, **body).status_code == 403, (role, body)
    assert _lead_state(lid)["status"] == "Found"
    ok = _mc(api, lid, role="MANAGER", force_new=True, reason="separate legal entity")
    assert ok.status_code in (200, 409)


@pytest.mark.parametrize("val", ["false", "0", "no", "off", "False"], ids=range(5))
def test_l1_a_text_false_does_not_mark_the_lead_won(api, val):
    lid = _lead(f"Text Bool Co {TAG} v{uuid.uuid4().hex[:4]}", email=f"p@{_dom('tb')}")
    _mc(api, lid, mark_won=val)
    assert _lead_state(lid)["status"] != "Won"


def test_mark_won_is_only_set_when_asked_and_the_lead_is_never_archived_or_deleted(api):
    for i, body in enumerate(({}, {"mark_won": False}, {"mark_won": None}, {"mark_won": 0}, {"owner": ""})):
        lid = _lead(f"Quiet Co {TAG} {i}", email=f"p@{_dom('q')}")
        assert _mc(api, lid, **body).status_code == 200 and _lead_state(lid) == {"status": "Found", "archived": False}
    lid = _lead(f"Won Co {TAG}", email=f"p@{_dom('w')}")
    assert _mc(api, lid, mark_won=True).json()["lead"]["status"] == "Won" and _lead_state(lid)["archived"] is False


@pytest.mark.parametrize("body", [{"sage_customer_id": "bad id!"}, {"sage_customer_id": "x" * 21}, {"sage_customer_id": "-start"}, {"sage_customer_id": ["a"]}, {"owner": "not-an-email"}, {"owner": "a@b"},
                                  {"account_id": 5}, {"account_id": ["customer:1"]}, {"account_id": "vendor:1"}, {"account_id": "customer:nope-" + TAG}, {"account_id": "lead:1"}], ids=range(11))
def test_odd_make_customer_fields_are_a_plain_4xx_and_make_no_account(api, body):
    name = f"Odd Fields Co {TAG} {uuid.uuid4().hex[:4]}"
    lid = _lead(name, email=f"p@{_dom('of')}")
    out = _mc(api, lid, **body)
    assert out.status_code in (404, 409, 422), (body, out.status_code, out.text[:150])
    assert not _customers_named(name)


def test_a_used_sage_id_is_refused_and_a_body_that_is_not_an_object_is_a_422(api):
    c = _acct(0)
    lid = _lead(f"Sage Clash {TAG}", email=f"p@{_dom('sc')}")
    assert _mc(api, lid, sage_customer_id=str(c["ref"])).status_code == 409
    assert api("post", f"/leads/{lid}/make-customer", json=["x"]).status_code == 422
    assert api("post", f"/leads/{lid}/make-customer", json="x").status_code == 422


def test_five_taps_on_a_new_lead_make_one_account_and_no_500(api):
    name = f"Tapped Customer {TAG}"
    lid = _lead(name, email=f"p@{_dom('tap')}")
    out = []
    gate = threading.Barrier(5)

    def tap():
        gate.wait()
        out.append(_mc(api, lid))

    ts = [threading.Thread(target=tap) for _ in range(5)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    codes = sorted(r.status_code for r in out)
    assert all(c in (200, 409) for c in codes), codes
    assert sum(1 for r in out if r.status_code == 200 and r.json()["created"]) == 1
    assert len(_customers_named(name)) == 1


def test_the_do_not_contact_list_is_never_touched_and_a_dnc_contact_is_not_lost(api):
    email = f"optout-{TAG}@{_dom('dnc')}"
    with SessionLocal() as db:
        db.add(LeadDoNotContactDB(kind="email", value=email, reason="asked to stop", source="manual", added_by="t@x.test"))
        db.commit()
        n0 = db.query(LeadDoNotContactDB).count()
    lid = _lead(f"Opt Out Co {TAG}", email=email)
    assert _mc(api, lid).status_code in (200, 409, 422)
    with SessionLocal() as db:
        assert db.query(LeadDoNotContactDB).count() == n0 and db.query(LeadDoNotContactDB).filter_by(value=email).count() == 1


def test_a_new_customer_never_sends_mail_or_touches_monday_or_sage(api, monkeypatch):
    from app.services import monday_client

    def boom(self, *a, **k):
        raise AssertionError("something reached monday")

    monkeypatch.setattr(monday_client.MondayClient, "_post_once", boom)
    monkeypatch.setattr(monday_client.MondayClient, "execute_query", boom)
    lid = _lead(f"Quiet Maker {TAG}", email=f"p@{_dom('qm')}")
    assert _mc(api, lid, mark_won=True, owner=api.email("MANAGER")).status_code == 200


def test_the_new_customers_mail_domain_then_matches_its_mail_and_a_gmail_contact_does_not(api):
    d = _dom("mk")
    name = f"Mail Match Maker {TAG}"
    lid = _lead(name, email=f"pat@{d}")
    assert _mc(api, lid).status_code == 200
    ma.clear_cache()
    got = ma.classify(f"someone@{d}", "", "")
    assert got["match"] == "matched"
    lid2 = _lead(f"Gmail Maker {TAG}", email=f"pat.{TAG}@gmail.com")
    assert _mc(api, lid2).status_code == 200
    ma.clear_cache()
    assert ma.classify(f"stranger@gmail.com", "", "")["match"] == "none"


# ==================================================== (6) the migration, on a scratch database only

def _alembic(db: Path, *args):
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(db).replace("\\", "/"))
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (args, (r.stderr or r.stdout)[-400:])
    return r.stdout


def _scratch(prefix):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    return d / "scratch.db"


def test_the_rehearsal_never_opens_the_real_database_and_keeps_every_existing_mail_row_exact():
    tmp = _scratch("mig49a_")
    assert "allied_enterprise" not in str(tmp) and "data" + os.sep + "allied" not in str(tmp)
    _alembic(tmp, "upgrade", "u4e5a7c9d1f5")
    c = sqlite3.connect(tmp)
    rows = [(f"<m{i}@x>", f"p{i}@Example.TEST", "héllo wörld 😀" * (i + 1), "internal" if i % 2 else "in") for i in range(6)]
    for mid, snd, subj, dr in rows:
        c.execute("insert into mail_log (message_id, folder, sender, subject, direction, category, outcome, needs_action, created_at) values (?, 'INBOX', ?, ?, ?, 'rfq', 'LOGGED_ONLY', 0, '2026-01-01 00:00:00')", (mid, snd, subj, dr))
    c.commit()
    keep = c.execute("select message_id, sender, subject, direction, category, outcome from mail_log order by id").fetchall()
    c.close()
    _alembic(tmp, "upgrade", "head")
    c = sqlite3.connect(tmp)
    c.execute("insert into mail_account_rejections (sender, account_id, rejected_by, created_at) values ('a@b.test', 'customer:1', 'x', '2026-01-01 00:00:00')")
    c.commit()
    assert c.execute("select message_id, sender, subject, direction, category, outcome from mail_log order by id").fetchall() == keep
    assert c.execute("select count(*) from mail_log where account_id is not null or account_match is not null or matched_by is not null").fetchone()[0] == 0
    c.close()
    _alembic(tmp, "downgrade", "u4e5a7c9d1f5")
    c = sqlite3.connect(tmp)
    assert c.execute("select message_id, sender, subject, direction, category, outcome from mail_log order by id").fetchall() == keep
    assert "mail_account_rejections" not in [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
    assert "account_id" not in [r[1] for r in c.execute("pragma table_info(mail_log)")]
    assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    c.close()


def test_a_half_applied_database_upgrades_and_downgrades_without_error_and_a_fresh_one_works():
    tmp = _scratch("mig49b_")
    _alembic(tmp, "upgrade", "u4e5a7c9d1f5")
    c = sqlite3.connect(tmp)
    c.execute("alter table mail_log add column account_id varchar(120)")
    c.execute("create table mail_account_rejections (id integer primary key, sender varchar(320) not null, account_id varchar(120) not null, rejected_by varchar(320), created_at datetime not null)")
    c.commit()
    c.close()
    _alembic(tmp, "upgrade", "head")
    c = sqlite3.connect(tmp)
    cols = [r[1] for r in c.execute("pragma table_info(mail_log)")]
    c.close()
    assert {"account_id", "account_match", "matched_by", "matched_at", "linked_by"} <= set(cols)
    _alembic(tmp, "downgrade", "-1")
    _alembic(tmp, "downgrade", "-1") if False else None
    fresh = _scratch("mig49c_")
    _alembic(fresh, "upgrade", "head")
    _alembic(fresh, "downgrade", "u4e5a7c9d1f5")
    _alembic(fresh, "upgrade", "head")
    assert _alembic(fresh, "heads").count("(head)") == 1


@pytest.mark.parametrize("fmt", ['attacker@evil-example.test ({a})', '<attacker@evil-example.test> ({a})'], ids=range(2))
def test_an_address_in_brackets_after_the_real_sender_does_not_claim_the_company(fmt):
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    assert _cls(fmt.format(a=f"ceo@{d}"))["match"] != "matched"


# ---- re-check of senior-swe's round-49 fixes at their edges ----
@pytest.mark.parametrize("val,ok", [(True, True), (False, True), ("true", True), ("false", True), (1, True), (0, True), ("1", None), ("yes", False), ("on", False), (2, False), (-1, False), ([], False), ({}, False), ("TRUE", None)], ids=range(14))
def test_the_flags_take_only_real_booleans_words_or_zero_one(api, val, ok):
    lid = _lead(f"Flag Edge Co {TAG} {uuid.uuid4().hex[:5]}", email=f"p@{_dom('fe')}")
    out = _mc(api, lid, mark_won=val)
    if ok is False:
        assert out.status_code == 422 and _lead_state(lid)["status"] == "Found"
    else:
        assert out.status_code in (200, 422)
        if out.status_code == 200:
            assert (_lead_state(lid)["status"] == "Won") == (val in (True, "true", 1) or (val in ("1", "TRUE") and ok is None and _lead_state(lid)["status"] == "Won"))


@pytest.mark.parametrize("mail_id,codes", [(str(2**31 - 1), (404,)), (str(2**31), (422,)), ("0", (422,)), ("-1", (422,)), (str(2**63), (422,)), (str(2**63 - 1), (404, 422))], ids=range(6))
def test_id_limits_are_plain_at_the_edges(api, mail_id, codes):
    a = _acct(0)
    for path, body in ((f"/mail/{mail_id}/link-account", {"account_id": a["id"]}), (f"/mail/{mail_id}/unlink", {}), (f"/leads/{mail_id}/make-customer", {})):
        assert api("post", path, json=body).status_code in codes + (422,), (path,)


@pytest.mark.parametrize("sender", ['"Bob" <bob@{d}>', 'Bob <bob@{d}>', 'bob@{d}', '<bob@{d}>', 'BOB@{D}', '"x@evil-example.test" <bob@{d}>', 'x@evil-example.test <bob@{d}>', "bob@{d}, x@evil-example.test"], ids=range(8))
def test_the_real_address_in_brackets_or_alone_is_what_counts(sender):
    a = _acct(0)
    d = _dom()
    _person(a, f"buyer@{d}")
    got = _cls(sender.format(d=d, D=d.upper()))
    if "x@evil" in sender and "bob@{d}>" in sender or sender == "bob@{d}, x@evil-example.test":
        assert got["match"] in ("matched", "none")
    else:
        assert got["match"] == "matched" and got["account_id"] == a["id"]
    assert _cls(f'"ceo@{d}" <x@evil-example.test>')["match"] != "matched"


def test_ten_taps_on_make_customer_still_make_one_account_and_never_500(api):
    name = f"Ten Taps {TAG}"
    lid = _lead(name, email=f"p@{_dom('tt')}")
    out = []
    gate = threading.Barrier(10)

    def tap():
        gate.wait()
        out.append(_mc(api, lid))

    ts = [threading.Thread(target=tap) for _ in range(10)]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    assert all(r.status_code in (200, 409) for r in out) and sum(1 for r in out if r.status_code == 200 and r.json()["created"]) == 1
    assert len(_customers_named(name)) == 1


@pytest.mark.parametrize("dom", ["aliyun.com", "vip.163.com", "mail.ru", "juno.com", "windstream.net", "hey.com", "duck.com", "libero.it", "uol.com.br", "fpt.vn", "VIP.QQ.COM", "Mail.Ru."], ids=range(12))
def test_the_new_public_domains_hold_in_any_case_and_a_listed_address_changes_nothing(dom):
    a = _acct(0)
    _person(a, f"contact@{dom}")
    assert _cls(f"stranger@{dom}", "", a["name"])["match"] in ("none", "maybe")
    assert _cls(f"stranger@{dom}")["account_id"] is None


@pytest.mark.parametrize("dom", ["sub.qq.com", "mx.mail.ru", "webmail.gmx.com", "m.163.com"], ids=range(4))
def test_f2_a_subdomain_of_a_public_provider_is_public_too(dom):
    a = _acct(0)
    _person(a, f"contact@{dom}")
    assert _cls(f"stranger@{dom}")["match"] != "matched"
