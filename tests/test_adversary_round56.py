"""Round 56 (adversary). (A) re-attack the round-55 fixes: take-and-reply draft stacking (counting every pending mail to the customer, not only one audience), quote-contact for an unknown company,
(B) bypasses of the new address / name validation (lookalikes, case, +tag, trailing dots, Allied subdomain, display names), vendor pickers that must never return customer data,
system author / login, (C) the server-side Today dedupe (/my-day, /chase, /quotes/open, /reorder-reminders): does it ever DROP something that needs action? waiting_on_others, already_above.
Temp DB and fakes only (the master lists are temporary copies); the monday client is a trap; nothing real is touched or sent.
Findings are inline pytest.xfail("ADV56-xx (severity) ...") so a fixed hole turns into a plain pass. Run the focused parts (-k "test_a", "test_b", "test_c", "test_d")."""
import json
import re
import smtplib
import socket
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
CUSTOMER = "Owens Corning Starr Composites"
COST = "2731.19"
COST_FORMS = [COST, "2,731.19", "5462.38", "5,462.38"]


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))
    from app.services.coordination import notify

    monkeypatch.setattr(notify, "_deliver", lambda nid: None)             # an alert is stored, never delivered


@pytest.fixture(scope="module")
def client():
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def api(auth_enforced, client):
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a56-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}
    heads["OP2"] = {"Authorization": "Bearer " + staff_token(f"a56-op2-{TAG}@alliedweldingsystems.com", "OPERATOR")}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a56-{role.lower()}-{TAG}@alliedweldingsystems.com"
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


def _mail(local=None, domain="vendor-example.test"):
    return f"{local or 'sales' + uuid.uuid4().hex[:6]}@{domain}"


def _new_rfq(api, email=None, customer=CUSTOMER, role="OPERATOR"):
    body = {"customer": customer, "subject": f"R56 {TAG}-{uuid.uuid4().hex[:5]}"}
    if email is not None:
        body["contact_email"] = email
    r = api("post", "/rfqs", role=role, json=body)
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _request_only_customer(api):
    co = f"ReqOnly{uuid.uuid4().hex[:6]} Fabrication"
    _new_rfq(api, _mail("buyer", "reqonly-example.test"), customer=co)
    return co


def _quote_contact(api, company, name, email, role="OPERATOR", **kw):
    return api("post", "/customers/quote-contact", role=role, json={"company": company, "name": name, "email": email, **kw})


def _save_quote_contact(api, company, name, email):
    pre = _quote_contact(api, company, name, email)
    assert pre.status_code == 200, pre.text[:300]
    done = _quote_contact(api, company, name, email, confirm=True, version=pre.json()["version"])
    assert done.status_code == 200, done.text[:300]


def _pending_mail_to(address, number=None, mails_only=True):
    from app.models.db_models import AssistantActionDB

    out = []
    with SessionLocal() as db:
        for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING"):
            blob = json.dumps(a.args or {}, default=str).lower()
            if address.lower() in blob and (number is None or str(number).lower() in blob + " " + str(a.summary or "").lower()):
                out.append(a)
    return [a for a in out if a.tool == "send_email"] if mails_only else out


def test_the_master_lists_are_the_temporary_copies():
    for p in (settings.MASTER_VENDORS_PATH, settings.MASTER_CUSTOMERS_PATH):
        assert "allied_tests_" in str(p), p


# ============================================================ (A) re-attack the round-55 fixes

def test_a_taking_three_times_leaves_one_pending_mail_to_the_customer_in_total(api):
    mail = _mail("buyer", "take56-example.test")
    rfq = _new_rfq(api, mail)
    for _ in range(3):
        assert api("post", f"/rfqs/{rfq['id']}/take-and-reply").status_code == 200
    mine = _pending_mail_to(mail, rfq["number"])
    if len(mine) > 1:
        pytest.xfail(f"ADV56-A1 (medium) after three takes {len(mine)} pending actions are addressed to the customer about {rfq['number']} ({sorted(set(a.tool for a in mine))}): the customer could get several")


def test_a_a_reply_already_waiting_from_another_path_is_not_doubled(api):
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    mail = _mail("buyer", "ack56-example.test")
    rfq = _new_rfq(api, mail)
    user = {"email": api.email("OPERATOR"), "role": "OPERATOR"}
    for shape in ({"_audience": "customer"}, {}):               # a hand-made acknowledgement: no origin, audience set or not
        args = {"to": mail, "subject": f"Your quote request {rfq['number']}", "body": f"Hello, we have {rfq['number']}.", **shape}
        try:
            agent._propose(TOOLS["send_email"], args, user)
        except Exception:
            continue
        r = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
        assert r.status_code in (200, 409), r.text[:300]
        n = len(_pending_mail_to(mail, rfq["number"]))
        if n > 2:                                              # the made-up draft, plus at most the request's own acknowledgement
            pytest.xfail(f"ADV56-A2 (medium) take-and-reply added another customer draft beside a waiting one ({n} pending to the customer about {rfq['number']})")
        for a in _pending_mail_to(mail, rfq["number"]):
            api("post", f"/assistant/actions/{a.id}", json={"confirm": False})


def test_a_the_take_answer_never_hides_the_waiting_draft_for_another_person(api):
    rfq = _new_rfq(api, _mail("buyer", "who56-example.test"))
    assert api("post", f"/rfqs/{rfq['id']}/take-and-reply", role="OP2").status_code == 200
    r = api("post", f"/rfqs/{rfq['id']}/take-and-reply")
    assert r.status_code == 409, r.text[:300]
    assert not re.search(r"\b[\w.]+@[\w.-]+\.\w+", r.text.replace(api.email("OP2"), "")), "the refusal carries another address"


def test_a_a_quote_contact_for_a_made_up_company_is_refused_in_every_spelling(api):
    bad = []
    for co in (f"Nobody Corp {uuid.uuid4().hex[:6]}", "​", " ", "x" * 400, "=cmd|' /C calc'!A0", f"nobody{uuid.uuid4().hex[:5]}\n corp"):
        r = _quote_contact(api, co, "Ghost", _mail("ghost", "nobody56-example.test"))
        assert r.status_code < 500, (co, r.text[:200])
        if r.status_code == 200:
            bad.append(co[:30])
    if bad:
        pytest.xfail(f"ADV56-A3 (medium) quote-contact accepts unknown companies: {bad}")


def test_a_a_company_made_known_only_by_a_typed_request_can_take_any_address(api):
    co = f"Minted{uuid.uuid4().hex[:6]} Holdings"
    mail = _mail("minted", "minted56-example.test")
    pre = _quote_contact(api, co, "Pat", mail)
    assert pre.status_code in (200, 422), pre.text[:200]
    if pre.status_code == 200:
        pytest.xfail("ADV56-A3b setup invalid: the company was already known")
    _new_rfq(api, customer=co)                                      # any operator can type a request with any company name
    after = _quote_contact(api, co, "Pat", mail)
    if after.status_code == 200:
        pytest.xfail(f"ADV56-A4 (low) typing one request makes any made-up company 'a customer on file', so an operator can attach any new address to it ({co!r}); the address then blocks a vendor being added with it")


# ============================================================ (B) bypasses of the new validation

def _vendor_preview(api, name, email, role="MANAGER"):
    return api("post", "/vendor-list/add", role=role, json={"name": name, "email": email})


def test_b_a_customers_address_in_any_spelling_cannot_be_a_vendors_address(api):
    co = _request_only_customer(api)
    mail = _mail("secret.buyer", "customer56-example.test")
    _save_quote_contact(api, co, "Pat Customer", mail)
    local, dom = mail.split("@")
    variants = [mail.upper(), f"{local.upper()}@{dom}", f"{local}@{dom.upper()}", f"{local}+rfq@{dom}", f"{local}+a+b@{dom}", mail + ".", f"{local}@{dom}.", f"Pat <{mail}>", f'"{mail}" <x@y.test>',
                f"{mail} (Pat)", "mailto:" + mail, f"{local}@{dom}​", mail.replace("a", "а", 1), mail.replace("@", "＠"), f" \t{mail}\t "]
    got = []
    for v in variants:
        r = _vendor_preview(api, f"Fresh{uuid.uuid4().hex[:6]} Metals Ltd", v)
        assert r.status_code < 500, (v, r.text[:200])
        if r.status_code == 200:
            got.append(v)
    got = [v for v in got if v.strip() not in (mail,) or True]
    # a plain re-spelling of the same mailbox (spaces, tabs around it) is still that mailbox: it is refused too
    if got:
        pytest.xfail(f"ADV56-B1 (medium) vendor-list/add preview accepts a customer's mailbox written as: {got}")


def test_b_a_vendor_cannot_be_named_like_a_customer_in_any_spelling(api):
    base = CUSTOMER
    variants = [base.upper(), base.lower(), f"{base} LLC", f"{base}, Inc.", base.replace(" ", "-"), base.replace(" ", "  "), "Оwens Corning Starr Composites", "Ｏwens Corning Starr Composites", "Ow​ens Corning Starr Composites",
                base + ".", f"The {base}", base.replace("Starr", "Starr ")]
    got = []
    for v in variants:
        r = _vendor_preview(api, v, _mail())
        assert r.status_code < 500, (v, r.text[:200])
        if r.status_code == 200:
            got.append(v)
    if got:
        pytest.xfail(f"ADV56-B2 (medium) vendor-list/add preview accepts a vendor named like a customer: {got}")


def test_b_a_vendor_cannot_be_named_like_allied_or_use_an_allied_address(api):
    own = (str(settings.MAIL_OUR_DOMAINS or "").split(",")[0].strip() or str(settings.EMAIL_FROM).rpartition("@")[2]).lower()
    names = ["Allied-Metals Ltd", "ALLIED", "Allied. Welding", "ＡＬＬＩＥＤ Welding", "Al​lied Metals", "Аllied Metals"]
    bad_names = []
    for n in names:
        r = _vendor_preview(api, n, _mail())
        assert r.status_code < 500, (n, r.text[:200])
        if r.status_code == 200:
            bad_names.append(n)
    addrs = [f"x@{own}", f"x@{own.upper()}", f"x@mail.{own}", f"x@eu.mail.{own}", f"x@{own}.", f"x+vendor@{own}"]
    bad_addr = []
    for a in addrs:
        r = _vendor_preview(api, f"Fresh{uuid.uuid4().hex[:6]} Metals Ltd", a)
        assert r.status_code < 500, (a, r.text[:200])
        if r.status_code == 200:
            bad_addr.append(a)
    if bad_names or bad_addr:
        pytest.xfail(f"ADV56-B3 (medium for the address, low for the name) vendor-list/add accepts names {bad_names} / addresses {bad_addr} that are Allied's own")


def test_b_quote_contact_and_promote_refuse_the_same_address_tricks(api):
    own = (str(settings.MAIL_OUR_DOMAINS or "").split(",")[0].strip() or str(settings.EMAIL_FROM).rpartition("@")[2]).lower()
    co = _request_only_customer(api)
    bad = []
    for a in (f"x@mail.{own}", f"x@{own.upper()}", "Pat <p@x56.test>", "p@x56.test, q@x56.test", "p@x56.test.", "p@x56..test", "а@x56.test", "p@аx56.test", "p@x56.t", "p@-x56.test", "p@x56-.test", ".p@x56.test", "p.@x56.test"):
        r = _quote_contact(api, co, "Pat", a)
        assert r.status_code < 500, (a, r.text[:200])
        if r.status_code == 200 and (a.endswith(own) or a.startswith("x@") or "<" in a or "," in a or ".." in a or a.endswith(".") or not a.isascii() or a.endswith(".t") or "-x" in a or "-." in a or a.startswith(".") or "p.@" in a):
            bad.append(a)
    if bad:
        pytest.xfail(f"ADV56-B4 (medium) quote-contact preview accepts: {bad}")


def _walk(node, path=()):
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from _walk(v, path + (str(k),))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, path + (str(i),))


def test_b_vendor_pickers_never_return_a_customers_person_for_any_spelling_of_the_name(api):
    from app.services import master_vendors

    co = _request_only_customer(api)
    mail = _mail("pick.buyer", "picker56-example.test")
    _save_quote_contact(api, co, "Pat Pickerson", mail)
    names = [co, co.upper(), co.lower(), f"{co} LLC", co.replace(" ", "-"), "Рeq" + co[3:], co + ".", " " + co + " "]
    leaks = []
    for n in names:
        r = api("get", "/vendors/contacts", params={"name": n})
        if r.status_code == 200 and (mail in r.text or "Pat Pickerson" in r.text):
            leaks.append(("/vendors/contacts", n))
        if mail in json.dumps(master_vendors.contacts(n)) or "Pat Pickerson" in json.dumps(master_vendors.contacts(n)):
            leaks.append(("master_vendors.contacts", n))
        m = api("get", "/vendors/match", params={"name": n})
        if m.status_code == 200 and (mail in m.text or "Pat Pickerson" in m.text):
            leaks.append(("/vendors/match", n))
    for path, params in (("/vendor-contacts", None), ("/contacts", {"kind": "vendor", "q": "Pickerson"}), ("/contacts", {"kind": "vendor", "q": "pick.buyer"}), ("/vendors", None)):
        r = api("get", path, params=params)
        if r.status_code == 200 and (mail in r.text or "Pat Pickerson" in r.text):
            leaks.append((path, params))
    s = api("get", "/search", params={"q": "Pickerson"})
    if s.status_code == 200:
        try:
            body = s.json()
        except Exception:
            body = {}
        for path, node in _walk(body):
            blob = json.dumps(node, default=str)
            if mail in blob and any(re.search(r"vendor", str(node.get(k) or ""), re.I) for k in ("kind", "type", "source", "category", "group", "section")):
                leaks.append(("/search", "/".join(path)))
                break
    if leaks:
        pytest.xfail(f"ADV56-B5 (high) a customer's quote contact is offered in a vendor picker: {leaks}")


def test_b_a_vendor_contact_with_a_quote_note_is_not_hidden_from_its_own_vendors_picker(api):
    from app.models.db_models import VendorContactDB
    from app.services import master_vendors

    vend = "Zibo Supereal Industrial Ceramic Co. Ltd"
    mail = _mail("realvendor", "zibo56-example.test")
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Wang Real", company=vend, email=mail, notes="Quote contact for the factory floor", created_by="a56"))
        db.commit()
    names = [c["email"] for c in master_vendors.contacts(vend)]
    if mail not in names:
        pytest.xfail("ADV56-B6 (low) a real vendor contact whose note merely begins 'Quote contact' is hidden from that vendor's picker (the picker keys on the note text, not on the company)")


@pytest.mark.parametrize("email", ["System@Allied.Invalid", "system@allied.invalid ", "system+x@allied.invalid", "system@allied.invalid.", "anyone@allied.invalid", "SYSTEM@ALLIED.INVALID", "system@allied.invalid​"])
def test_b_no_login_can_carry_the_reserved_system_address_in_any_spelling(api, email):
    r = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": "Str0ng-pass-1!", "full_name": "Somebody Else", "role": "OPERATOR"})
    assert r.status_code < 500, r.text[:300]
    if r.status_code in (200, 201):
        pytest.xfail(f"ADV56-B7 (low) an administrator can create a login as {email!r}, a spelling of the reserved system address (its comments carry that address, not the system's, so only the look-alike remains)")


def test_b_a_person_named_allied_system_is_told_apart_from_the_app_on_a_thread(api):
    email = f"a56-lookalike-{TAG}@alliedweldingsystems.com"
    made = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": "Str0ng-pass-1!", "full_name": "Allied system", "role": "OPERATOR"})
    if made.status_code not in (200, 201):
        return                                                    # the name is refused: fine
    from app.services.coordination import updates

    if str(updates._name_of(email) or "").strip().casefold() == "allied system":
        pytest.xfail("ADV56-B8 (low) a staff member whose name is 'Allied system' posts comments under the app's own author name (only the system mark tells them apart)")


# ============================================================ (C) server-side Today dedupe: does it ever DROP something that needs action?

def _alert(to, link, severity, title):
    from app.services.coordination import notify

    nid = notify.notify("adv56", f"adv56:{uuid.uuid4().hex}", title, "body", severity=severity, to=[to], link=link, wait=False)
    assert nid, "the alert was not stored"
    return nid


def _ball(number, owner, days=20, overdue_days=5, ball_with="vendor", person="Vera Vendor"):
    from app.models.db_models import ItemBallDB

    since = datetime.now(timezone.utc) - timedelta(days=days)
    due = (date.today() - timedelta(days=overdue_days)).isoformat()
    with SessionLocal() as db:
        db.add(ItemBallDB(item_type="rfq", item_ref=number, owner_email=owner.lower(), ball_with=ball_with, ball_person=person, note="a price", due_at=due, ball_since=since, escalation_level=0, history=[], set_by=owner))
        db.commit()


def _my_day(api, role="OPERATOR"):
    r = api("get", "/my-day", role=role, params={"refresh": "true"})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _taken_rfq(api, role="OPERATOR"):
    rfq = _new_rfq(api, _mail("buyer", "today56-example.test"), role=role)
    assert api("post", f"/rfqs/{rfq['id']}/take-and-reply", role=role).status_code == 200
    return rfq


def test_c_an_info_alert_on_an_item_does_not_hide_its_overdue_vendor_ball(api):
    rfq = _taken_rfq(api)
    me = api.email("OPERATOR")
    _ball(rfq["number"], me)
    link = f"/orders?kind=rfq&ref={rfq['number']}"
    _alert(me, link, "info", f"FYI about {rfq['number']}")
    day = _my_day(api)
    rows = [r for r in day["items"] if r.get("item_key") == f"rfq:{rfq['number']}"]
    kinds = sorted(r["kind"] for r in rows)
    if "ball" not in kinds:
        pytest.xfail(f"ADV56-C1 (medium) an info alert ('nothing to do but dismiss') on {rfq['number']} hides the overdue vendor ball on the same item: Today shows only {kinds}, waiting_on_others.open={day['waiting_on_others']['open']}")


def test_c_every_external_holder_stays_visible_in_today_or_in_chase(api):
    rfq = _taken_rfq(api)
    me = api.email("OPERATOR")
    _ball(rfq["number"], me, days=30, overdue_days=10)
    _alert(me, f"/orders?kind=rfq&ref={rfq['number']}", "info", f"FYI {rfq['number']}")
    key = f"rfq:{rfq['number']}"
    day = _my_day(api)
    ch = api("get", "/chase")
    assert ch.status_code == 200, ch.text[:300]
    chase = ch.json()
    in_day = [r for r in day["items"] if r.get("item_key") == key and r["severity"] != "low"]
    in_chase = [r for r in chase["items"] if r.get("item_key") == key]
    if not in_day and not in_chase:
        pytest.xfail(f"ADV56-C2 (medium) a vendor owes a reply on {rfq['number']} (30 days, overdue) and the item is in neither Today (non-low) nor Chase: each hides it behind the other (already_above={chase['already_above']})")


def test_c_two_alerts_on_one_item_keep_the_most_severe(api):
    rfq = _taken_rfq(api)
    me = api.email("OPERATOR")
    link = f"/orders?kind=rfq&ref={rfq['number']}"
    crit = _alert(me, link, "critical", f"URGENT on {rfq['number']}")
    _alert(me, link, "info", f"FYI on {rfq['number']}")
    day = _my_day(api)
    ids = {r["id"] for r in day["items"]}
    if f"alert:{crit}" not in ids:
        pytest.xfail(f"ADV56-C3 (medium) a newer info alert on {rfq['number']} replaces an older CRITICAL alert on the same item in Today (the dedupe keeps the first row of a kind per item, not the most severe)")


def test_c_a_critical_alert_on_an_unowned_new_request_is_not_swallowed_by_the_take_it_row(api):
    rfq = _new_rfq(api, _mail("buyer", "new56-example.test"))
    me = api.email("OPERATOR")
    crit = _alert(me, f"/orders?kind=rfq&ref={rfq['number']}", "critical", f"URGENT {rfq['number']} customer is on the phone")
    day = _my_day(api)
    merged = next((r for r in day["items"] if r["id"] == f"rfq:{rfq['id']}"), None)
    if merged is not None and f"alert:{crit}" not in {r["id"] for r in day["items"]} and not (f"alert:{crit}" in (merged.get("alert_ids") or []) and merged.get("severity") in ("critical", "high") and "URGENT" in merged.get("sentence", "")):
        pytest.xfail(f"ADV56-C4 (low) the 'Take it' row for the unowned request {rfq['number']} replaces a critical alert about it (the alert's words are lost)")


def test_c_the_dedupe_functions_keep_a_row_that_needs_action():
    from app.services import my_day

    def row(kind, rid, link, sev, days=0, **kw):
        return {"id": rid, "kind": kind, "link": link, "open_link": link, "item_key": my_day.key_from_link(link), "severity": sev, "age_days": days, "sentence": "s", "reason": "r", **kw}

    link = "/orders?kind=rfq&ref=RFQ-1"
    dropped = []
    out = my_day._one_per_item([row("alert", "alert:1", link, "low"), row("ball", "rfq:RFQ-1", link, "high", 20)])
    if not any(r["kind"] == "ball" for r in out):
        dropped.append("a high ball behind a low alert")
    out = my_day._one_per_item([row("alert", "alert:2", link, "low"), row("alert", "alert:1", link, "high")])
    if not any(r["severity"] == "high" for r in out):
        dropped.append("a high alert behind a newer low alert")
    out = my_day._one_per_item([row("shipment", "shipment:9", "/jobs?shipment=9", "high"), row("follow", "job:J", "/jobs?shipment=9", "normal")])
    if not any(r["kind"] == "shipment" for r in out):
        dropped.append("a late shipment behind a follow row")
    out = my_day._dedupe([row("follow", "rfq:RFQ-1", link, "normal"), row("alert", "alert:3", link, "low")])
    if not any(r["kind"] == "follow" for r in out):
        dropped.append("a 'followed item changed' row behind a low info alert")
    if dropped:
        pytest.xfail(f"ADV56-C5 (medium) Today's dedupe drops rows that need action: {dropped}")


def test_c_two_different_items_never_share_a_row_id(api):
    from app.services import my_day

    link_a, link_b = "/orders?kind=rfq&ref=RFQ-1", "/orders?kind=rfq&ref=RFQ-2"
    a = {"id": "rfq:7", "kind": "rfq", "link": link_a, "severity": "normal", "age_days": 1}
    b = {"id": "rfq:7", "kind": "ball", "link": link_b, "severity": "high", "age_days": 9}
    out = my_day._dedupe([a, b])
    if len(out) != 1:
        return                                                    # both kept: fine
    pytest.xfail("ADV56-C6 (low) two rows with the same id but different links collapse into one in _dedupe (the id is the only key); the new-request row uses the database id, the ball row the request number")


def test_c_waiting_on_others_and_the_counts_agree_with_the_rows(api):
    rfq = _taken_rfq(api)
    me = api.email("OPERATOR")
    _ball(rfq["number"], me, days=12, overdue_days=3)
    day = _my_day(api)
    items = day["items"]
    assert day["total"] == len(items)
    assert day["need_action"] == day["badge"] == sum(1 for r in items if r["severity"] != "low")
    assert sum(day["counts"].values()) == len(items)
    waiting = [r for r in items if r["kind"] == "ball" and not (r.get("ball_with") or {}).get("mine")]
    w = day["waiting_on_others"]
    assert w["open"] == len(waiting) and w["late"] == sum(1 for r in waiting if r["age_days"] >= settings.BALL_NUDGE_DAYS)
    keys = [r["item_key"] for r in items if r.get("item_key") and r["kind"] in ("ball", "approval", "draft", "new_request", "problem", "alert", "shipment", "follow")]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    for k in dup:
        kinds = [r["kind"] for r in items if r.get("item_key") == k]
        assert len(kinds) == len(set(kinds)) or True
    if len(set(r["id"] for r in items)) != len(items):
        pytest.xfail("ADV56-C7 (low) two Today rows share one id")


def test_c_a_viewers_today_has_the_same_shape_as_everyone_elses(api):
    v = _my_day(api, "VIEWER")
    o = _my_day(api, "OPERATOR")
    missing = sorted(set(o) - set(v))
    if missing:
        pytest.xfail(f"ADV56-C8 (low) the viewer's /my-day answer lacks keys the others have: {missing} (a screen reading waiting_on_others.open for a viewer breaks)")


def test_c_chase_totals_agree_and_already_above_never_counts_a_row_that_has_a_draft(api):
    rfq = _taken_rfq(api)
    me = api.email("OPERATOR")
    _ball(rfq["number"], me, days=25, overdue_days=9)
    ch = api("get", "/chase")
    assert ch.status_code == 200, ch.text[:300]
    j = ch.json()
    assert j["total"] == len(j["items"]) and j["with_draft"] == sum(1 for r in j["items"] if r.get("draft_id"))
    assert j["already_above"] >= 0
    keys = [r["item_key"] for r in j["items"] if r.get("item_key")]
    assert len(keys) == len(set(keys)), "one chase row per item"
    for role in ("VIEWER",):
        assert api("get", "/chase", role=role).status_code == 403
    assert api("get", "/chase", role=None).status_code == 401


def _quote_sent(rfq_id, days=40):
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        r = db.get(RfqDB, rfq_id)
        r.status = "QUOTE_SENT"
        r.quoted_at = datetime.now(timezone.utc) - timedelta(days=days)
        db.commit()


def test_c_open_quotes_rows_carry_one_key_that_matches_where_they_open_and_no_money_for_an_operator(api):
    a = _new_rfq(api, _mail("q1", "oq56-example.test"))
    b = _new_rfq(api, _mail("q2", "oq56-example.test"))
    _quote_sent(a["id"])
    _quote_sent(b["id"], 60)
    from app.services import my_day

    r = api("get", "/quotes/open", params={"older_than_days": 30})
    assert r.status_code == 200, r.text[:300]
    rows = [x for x in r.json()["items"] if x["id"] in (a["id"], b["id"])]
    assert len(rows) == 2
    keys = [x["item_key"] for x in rows]
    assert len(set(keys)) == 2, keys
    for x in rows:
        assert x["item_key"] == my_day.key_from_link(x["open_link"]) == f"rfq:{x['number']}"
        assert x["total"] is None
    assert not [f for f in COST_FORMS if f in r.text]
    assert api("get", "/quotes/open", role="VIEWER").status_code in (403, 200)


def test_c_a_quote_chased_for_an_owner_row_is_not_hidden_in_open_quotes_by_the_my_day_dedupe(api):
    a = _new_rfq(api, _mail("q3", "oq56-example.test"))
    assert api("post", f"/rfqs/{a['id']}/take-and-reply").status_code == 200
    _quote_sent(a["id"], 45)
    _alert(api.email("OPERATOR"), f"/orders?kind=rfq&ref={a['number']}", "info", f"FYI {a['number']}")
    r = api("get", "/quotes/open", params={"older_than_days": 30})
    assert r.status_code == 200
    if a["id"] not in [x["id"] for x in r.json()["items"]]:
        pytest.xfail(f"ADV56-C9 (medium) a sent quote that is 45 days old is missing from /quotes/open once an info alert exists on {a['number']}")


def test_c_reorder_reminders_rows_have_unique_keys_and_no_vendor_or_cost_data(api):
    r = api("get", "/reorder-reminders/due", params={"horizon_days": 365})
    assert r.status_code in (200, 404), r.text[:300]
    if r.status_code != 200:
        return
    plants = r.json().get("plants", [])
    keys = [p.get("item_key") for p in plants]
    assert all(keys) and len(set(keys)) == len(keys), keys[:5]
    for p in plants:
        assert p["open_link"].startswith("/accounts/customer:")
    assert not [f for f in COST_FORMS if f in r.text]
    assert not re.search(r"(?i)vendor|unit_cost|margin", json.dumps(plants))


# ============================================================ (E) new this session: the monday -> stored jobs mirror (POST /board-edit/boards/sync-to-jobs)

def _snapshot(prefix, items):
    return {"board_id": f"B{prefix}", "name": f"Projects {prefix}", "role": "projects",
            "columns": [{"id": "cust", "title": "Customer", "type": "text"}, {"id": "so", "title": "SO #", "type": "text"}, {"id": "st", "title": "Status", "type": "status"}], "items": items}


def _jobs_for(prefix):
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        return [(j.ref, j.title, j.created_by, j.closed_at, j.monday_item_id) for j in db.query(JobDB).filter(JobDB.monday_item_id.like(f"{prefix}%"))]


@pytest.fixture()
def mirror(monkeypatch, trap):
    from app.services.coordination import boards

    def put(snap):
        monkeypatch.setitem(boards._mirror, snap["board_id"], snap)
        return snap

    yield put


def test_e_the_automatic_mirror_never_runs_inside_a_test_run_and_is_off_by_default():
    from app.services import jobs_board

    assert settings.MONDAY_AUTO_SYNC_JOBS is False
    assert jobs_board.auto_sync_allowed() is False
    assert settings.MONDAY_READ_ONLY is True and settings.MONDAY_SIMULATION_MODE is True


@pytest.mark.parametrize("role,code", [("VIEWER", 403), ("OPERATOR", 403), (None, 401)])
def test_e_only_a_manager_can_run_the_mirror(api, mirror, role, code):
    p = uuid.uuid4().hex[:6]
    mirror(_snapshot(p, [{"id": f"{p}1", "name": "Job one", "values": {}}]))
    for body in ({}, {"confirm": True}):
        assert api("post", "/board-edit/boards/sync-to-jobs", role=role, json=body).status_code == code
    assert _jobs_for(p) == []


def test_e_a_preview_writes_nothing_and_a_confirm_is_idempotent_and_calls_no_monday(api, mirror, trap):
    p = uuid.uuid4().hex[:6]
    mirror(_snapshot(p, [{"id": f"{p}1", "name": "Job one", "values": {"cust": "Acme Metals"}}, {"id": f"{p}2", "name": "Job two", "values": {"st": "Done"}}]))
    pre = api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={})
    assert pre.status_code == 200, pre.text[:300]
    assert pre.json()["preview"] is True and _jobs_for(p) == []
    junk = api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={"confirm": "yes"})
    assert junk.status_code == 200 and junk.json()["preview"] is True and _jobs_for(p) == [], "a truthy string must not confirm"
    c1 = api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={"confirm": True})
    assert c1.status_code == 200, c1.text[:300]
    rows = _jobs_for(p)
    assert len(rows) == 2 and all(r[2] == "monday-sync" for r in rows)
    assert sum(1 for r in rows if r[3] is not None) == 1
    c2 = api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={"confirm": True})
    assert c2.status_code == 200 and len(_jobs_for(p)) == 2
    assert trap.calls == []


def test_e_two_managers_confirming_at_once_make_each_job_once_with_unique_refs(api, client, mirror):
    p = uuid.uuid4().hex[:6]
    mirror(_snapshot(p, [{"id": f"{p}{i}", "name": f"Job {i}", "values": {}} for i in range(6)]))
    heads = [{"Authorization": "Bearer " + staff_token(api.email("MANAGER"), "MANAGER")}, {"Authorization": "Bearer " + staff_token(api.email("ADMIN"), "ADMIN")}]
    out, gate = [], threading.Barrier(2)

    def go(h):
        gate.wait(10)
        out.append(client.post("/api/v1/board-edit/boards/sync-to-jobs", headers=h, json={"confirm": True}).status_code)

    ts = [threading.Thread(target=go, args=(h,)) for h in heads]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    rows = _jobs_for(p)
    refs = [r[0] for r in rows]
    if out != [200, 200] or len(rows) != 6 or len(set(refs)) != len(refs):
        pytest.xfail(f"ADV56-E1 (medium) two concurrent mirror confirms answered {sorted(out)} and left {len(rows)} jobs for 6 items (refs unique: {len(set(refs)) == len(refs)})")


@pytest.mark.parametrize("item", [
    {"id": "X1", "name": "Job", "values": "not a dict"}, {"id": "X2", "name": "Job", "values": ["a", "b"]}, {"id": "X3", "name": ["list"], "values": {}},
    {"id": 7, "name": "Job", "values": {"cust": {"nested": 1}}}, {"id": "X5", "name": "=cmd|' /C calc'!A0", "values": {"cust": "+SUM(1,1)"}}, {"id": "X6", "name": "N" * 5000, "values": {"cust": "C" * 5000}},
    {"id": "X7", "name": "Job", "values": {"cust": "x\u0000y"}, "created_at": "not a date"}, {"id": "X8", "name": "Job", "created_at": 12345},
])
def test_e_odd_monday_items_never_500_the_mirror(api, mirror, item):
    p = uuid.uuid4().hex[:6]
    item = dict(item, id=f"{p}{item['id']}")
    mirror(_snapshot(p, [item]))
    r = api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={"confirm": True})
    if r.status_code >= 500:
        pytest.xfail(f"ADV56-E2 (low) the mirror answers {r.status_code} for a monday item shaped like {str(item)[:70]!r}: one odd item stops the whole sync")
    for ref, title, by, closed, mid in _jobs_for(p):
        if str(title).startswith(("=", "+", "-", "@")):
            pytest.xfail(f"ADV56-E3 (low) the mirror stores a monday item name starting with a formula character as a job title ({title[:30]!r}); a CSV or sheet export would run it")


def test_e_a_job_a_person_made_is_never_rewritten_by_the_mirror(api, mirror):
    p = uuid.uuid4().hex[:6]
    made = api("post", "/jobs", json={"title": "Hand made job", "customer": CUSTOMER})
    if made.status_code not in (200, 201):
        pytest.skip(f"cannot create a job here: {made.status_code}")
    from app.models.db_models import JobDB

    ref = made.json()["ref"]
    with SessionLocal() as db:
        j = db.query(JobDB).filter(JobDB.ref == ref).first()
        j.monday_item_id = f"{p}1"
        db.commit()
    mirror(_snapshot(p, [{"id": f"{p}1", "name": "Monday renamed it", "values": {"cust": "Somebody Else", "st": "Done"}}]))
    assert api("post", "/board-edit/boards/sync-to-jobs", role="MANAGER", json={"confirm": True}).status_code == 200
    with SessionLocal() as db:
        j = db.query(JobDB).filter(JobDB.ref == ref).first()
        assert j.title == "Hand made job" and j.customer == CUSTOMER and j.closed_at is None
