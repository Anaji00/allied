"""Spec A: mail to company. The matcher (unique domain matched; shared domain or alias is a maybe with candidates; public-provider and Allied senders none; case-insensitive; no sender), manual links, rejections,
roles, dry run, the company timeline, and no outbound calls. Temporary database; nothing is sent."""
import smtplib
import socket
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import CustomerAliasDB, MailAccountRejectionDB, MailLogDB, VendorContactDB
from app.services import mail_accounts as ma
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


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


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"ma-{role.lower()}@alliedweldingsystems.com", role)}


@pytest.fixture()
def world(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    cache = get_entity_matcher().customers_cache
    vendors = get_entity_matcher().vendors_cache
    monkeypatch.setitem(cache, f"UN-{tag}", {"customer_id": f"UN-{tag}", "customer_name": f"Unique Quarry {tag}", "email": f"buyer@unique-{tag}.test", "contact_name": "A"})
    monkeypatch.setitem(cache, f"SH1-{tag}", {"customer_id": f"SH1-{tag}", "customer_name": f"Shared One {tag}", "email": f"a@shared-{tag}.test", "contact_name": "B"})
    monkeypatch.setitem(cache, f"SH2-{tag}", {"customer_id": f"SH2-{tag}", "customer_name": f"Shared Two {tag}", "email": f"c@shared-{tag}.test", "contact_name": "C"})
    monkeypatch.setitem(cache, f"AL-{tag}", {"customer_id": f"AL-{tag}", "customer_name": f"Alias Cement {tag}", "email": "", "contact_name": ""})
    monkeypatch.setitem(vendors, f"V-{tag}", {"vendor_name": f"Zibo Metal {tag}", "email": f"q@zibo-{tag}.test", "phone": ""})
    ma.clear_cache()
    return {"tag": tag, "un": f"customer:UN-{tag}", "sh": [f"customer:SH1-{tag}", f"customer:SH2-{tag}"], "al": f"customer:AL-{tag}", "vendor": f"vendor:V-{tag}"}


def _mail(sender, name="", subject="hello", direction="in"):
    mid = f"<{uuid.uuid4().hex}@x>"
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=mid, folder="INBOX", sender=sender, sender_name=name, recipients="sales@alliedweldingsystems.com", subject=subject, direction=direction, category="rfq",
                         outcome="LOGGED_ONLY", needs_action=False, received_at=datetime.now(timezone.utc)))
        db.commit()
        return db.query(MailLogDB).filter_by(message_id=mid).first().id


def _row(mail_id):
    with SessionLocal() as db:
        r = db.get(MailLogDB, mail_id)
        return {"account_id": r.account_id, "match": r.account_match, "by": r.matched_by, "linked_by": r.linked_by}


def test_the_rules_unique_domain_shared_domain_alias_free_mail_own_domain_case_and_no_sender(world):
    t = world["tag"]
    m = ma._maps()
    u = ma.classify(f"Buyer <BUYER@UNIQUE-{t}.TEST>", "", "x", m, set())
    assert u == {"match": "matched", "by": "domain", "candidates": [world["un"]], "account_id": world["un"]}                         # case-insensitive
    s = ma.classify(f"someone@shared-{t}.test", "", "x", m, set())
    assert s["match"] == "maybe" and s["by"] == "domain" and set(s["candidates"]) == set(world["sh"]) and s["account_id"] is None
    assert ma.classify("x@gmail.com", "", f"re: Unique Quarry {t}", m, set())["match"] == "none"                                      # public provider: never matched, even by name
    assert ma.classify("x@yahoo.co.uk", "", "x", m, set())["match"] == "none"
    assert ma.classify("staff@alliedweldingsystems.com", "", f"Unique Quarry {t}", m, set())["match"] == "none"                       # Allied's own domain
    assert ma.classify("", "", "x", m, set())["match"] == "none" and ma.classify(None, None, None, m, set())["match"] == "none"        # no sender
    assert ma.classify(f"x@unknown-{t}.test", "", "x", m, set())["match"] == "none"
    a = ma.classify(f"x@unknown-{t}.test", "Pat", f"Question about ALIAS CEMENT {t}", m, set())                                       # a company name in the subject, case-insensitive
    assert a["match"] == "maybe" and a["by"] == "alias" and a["candidates"] == [world["al"]]
    assert ma.classify(f"x@unknown-{t}.test", "", f"Question about Alias Cementation {t}", m, set())["match"] == "none"                 # whole words only


def test_a_listed_spelling_is_an_alias_hit(world):
    t = world["tag"]
    with SessionLocal() as db:
        db.add(CustomerAliasDB(alias=f"UQX{t}", canonical=f"Unique Quarry {t}"))
        db.commit()
    ma.clear_cache()
    r = ma.classify(f"x@nowhere-{t}.test", "", f"invoice for uqx{t}", ma._maps(), set())
    assert r["match"] == "maybe" and r["by"] == "alias" and r["candidates"] == [world["un"]]


def test_the_matcher_fills_the_columns_when_a_mail_is_logged_and_never_for_internal_mail(world):
    from app.services import mail_log

    t = world["tag"]
    mid = f"<w-{uuid.uuid4().hex}@x>"
    assert mail_log.record(mid, "INBOX", f"buyer@unique-{t}.test", "Buyer", "sales@alliedweldingsystems.com", "RFQ please", datetime.now(timezone.utc), "in", "rfq", "s", "LOGGED_ONLY", False)
    with SessionLocal() as db:
        r = db.query(MailLogDB).filter_by(message_id=mid).first()
        assert (r.account_id, r.account_match, r.matched_by) == (world["un"], "matched", "domain") and r.matched_at is not None
    inner = _mail(f"buyer@unique-{t}.test", direction="internal")
    assert ma.relink(dry_run=False)["skipped_internal"] >= 1 and _row(inner)["match"] is None


def test_a_manual_link_survives_a_rerun_and_unlink_with_a_rejection_is_not_suggested_again(client, world):
    t = world["tag"]
    mid = _mail(f"buyer@unique-{t}.test")
    ma.relink(dry_run=False)
    assert _row(mid)["match"] == "matched" and _row(mid)["by"] == "domain"
    # a person links it somewhere else by hand: the matcher never changes it
    r = client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": world["sh"][0]}, headers=H("OPERATOR"))
    assert r.status_code == 200 and r.json()["account"]["id"] == world["sh"][0] and r.json()["matched_by"] == "manual"
    ma.relink(dry_run=False)
    assert _row(mid) == {"account_id": world["sh"][0], "match": "matched", "by": "manual", "linked_by": "ma-operator@alliedweldingsystems.com"}
    # unlink with a rejection: the pair is never suggested again
    other = _mail(f"buyer@unique-{t}.test")
    ma.relink(dry_run=False)
    u = client.post(f"/api/v1/mail/{other}/unlink", json={"remember_rejection": True}, headers=H("OPERATOR"))
    assert u.status_code == 200 and u.json()["account"] is None and u.json()["account_match"] == "none"
    with SessionLocal() as db:
        assert db.query(MailAccountRejectionDB).filter_by(sender=f"buyer@unique-{t}.test", account_id=world["un"]).count() == 1
    ma.relink(dry_run=False)
    assert _row(other)["match"] == "none"                                                                                          # not re-suggested
    again = _mail(f"buyer@unique-{t}.test")
    ma.relink(dry_run=False)
    assert _row(again)["match"] == "none"


def test_remember_needs_a_manager_and_adds_the_sender_to_the_company(client, world):
    t = world["tag"]
    mid = _mail(f"newperson@brandnew-{t}.test", "New Person")
    assert client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": world["un"], "remember": True}, headers=H("OPERATOR")).status_code == 403
    assert _row(mid)["match"] in (None, "none")
    ok = client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": world["un"], "remember": True}, headers=H("MANAGER"))
    assert ok.status_code == 200
    with SessionLocal() as db:
        assert db.query(VendorContactDB).filter_by(company=f"Unique Quarry {t}", email=f"newperson@brandnew-{t}.test").count() == 1
    later = _mail(f"someone.else@brandnew-{t}.test")
    ma.relink(dry_run=False)
    assert _row(later)["account_id"] == world["un"] and _row(later)["by"] == "domain"                                           # the company's domain is now known


def test_dry_run_changes_nothing_and_a_manager_runs_it(client, world):
    t = world["tag"]
    mid = _mail(f"buyer@unique-{t}.test")
    r = client.post("/api/v1/mail/relink", headers=H("MANAGER"))
    assert r.status_code == 200 and r.json()["dry_run"] is True and r.json()["would_change"] >= 1 and _row(mid)["match"] is None
    assert client.post("/api/v1/mail/relink", params={"dry_run": "false"}, headers=H("MANAGER")).json()["dry_run"] is False and _row(mid)["match"] == "matched"
    assert client.post("/api/v1/mail/relink", headers=H("OPERATOR")).status_code == 403 and client.post("/api/v1/mail/relink", headers=H("VIEWER")).status_code == 403


def test_viewers_are_read_only_and_unknown_mail_or_company_is_a_404(client, world):
    t = world["tag"]
    mid = _mail(f"buyer@unique-{t}.test")
    assert client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": world["un"]}, headers=H("VIEWER")).status_code == 403
    assert client.post(f"/api/v1/mail/{mid}/unlink", json={}, headers=H("VIEWER")).status_code == 403
    assert client.post("/api/v1/mail/99999999/link-account", json={"account_id": world["un"]}, headers=H()).status_code == 404
    assert client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": "customer:NOPE"}, headers=H()).status_code == 404
    assert client.post(f"/api/v1/mail/{mid}/link-account", json={"account_id": "carrier:x"}, headers=H()).status_code in (404, 422)


def test_the_mail_list_shows_the_account_and_candidates_and_filters_by_account(client, world):
    t = world["tag"]
    one, two = _mail(f"buyer@unique-{t}.test", subject=f"ONE{t}"), _mail(f"someone@shared-{t}.test", subject=f"TWO{t}")
    ma.relink(dry_run=False)
    rows = client.get("/api/v1/mail", params={"q": t, "include_quiet": "true"}, headers=H()).json()["mail"]
    by = {r["id"]: r for r in rows}
    assert by[one]["account"] == {"id": world["un"], "name": f"Unique Quarry {t}"} and by[one]["account_match"] == "matched" and by[one]["candidates"] == []
    assert by[two]["account"] is None and by[two]["account_match"] == "maybe" and {c["id"] for c in by[two]["candidates"]} == set(world["sh"])
    only = client.get("/api/v1/mail", params={"account_id": world["un"], "include_quiet": "true"}, headers=H()).json()["mail"]
    assert one in {r["id"] for r in only} and two not in {r["id"] for r in only}


def test_the_company_timeline_has_matched_mail_and_maybe_mail_only_when_asked(client, world):
    t = world["tag"]
    _mail(f"buyer@unique-{t}.test", subject=f"MATCHED-{t}")
    _mail(f"someone@shared-{t}.test", subject=f"MAYBE-{t}")
    ma.relink(dry_run=False)
    plain = client.get(f"/api/v1/accounts/{world['sh'][0]}/timeline", params={"kinds": "email"}, headers=H()).json()["events"]
    assert not [e for e in plain if f"MAYBE-{t}" in e["title"]]
    asked = client.get(f"/api/v1/accounts/{world['sh'][0]}/timeline", params={"kinds": "email", "include_maybe": "true"}, headers=H()).json()["events"]
    assert [e for e in asked if f"MAYBE-{t}" in e["title"]]
    mine = client.get(f"/api/v1/accounts/{world['un']}/timeline", params={"kinds": "email"}, headers=H()).json()["events"]
    assert [e for e in mine if f"MATCHED-{t}" in e["title"]] and not [e for e in mine if f"MAYBE-{t}" in e["title"]]
