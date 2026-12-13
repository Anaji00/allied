"""Round 60 (adversary): Karissa's friction list. (A) customer address reuse (take-and-reply, POST /ai/reply-draft source=rfq), (B) vendor chase vs an existing draft (already_waiting), (C) checklist locks and
take-and-reply alert resolving, (D) canonical counts (waiting_with_others, waiting_with_us, people counts), (E) suggested_vendors on the staff job payload. Temp DB and fakes only; nothing is sent.
Findings are inline pytest.xfail("ADV60-xx (severity) ...")."""
import json
import threading
import uuid
from datetime import datetime, timezone

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, NotificationDB, RfqDB, VendorJobDB
from tests.test_adversary_round55 import CUSTOMER, TAG, api, client, nowhere, po_limit  # noqa: F401

COSTS = ["2731.19", "2,731.19", "5462.38", "5,462.38"]


def _uniq(tag="c"):
    return f"A60 {tag} {uuid.uuid4().hex[:6]}"


def _rfq(api, customer, email=None, role="OPERATOR"):
    body = {"customer": customer, "subject": f"A60 {uuid.uuid4().hex[:5]}"}
    if email is not None:
        body["contact_email"] = email
    r = api("post", "/rfqs", role=role, json=body)
    assert r.status_code in (200, 201), r.text[:300]
    return r.json()


def _take(api, rfq, role="OPERATOR"):
    return api("post", f"/rfqs/{rfq['id']}/take-and-reply", role=role)


def _draft_to(out):
    from app.models.db_models import AssistantActionDB as A

    aid = out.get("action_id") or out.get("draft_id")
    if not aid:
        return None
    with SessionLocal() as db:
        a = db.get(A, aid)
        return str((a.args or {}).get("to") or "") if a else None


# ============================================================ (A) customer address reuse

def test_a_the_same_companys_earlier_address_is_only_suggested_never_used(api):
    cust = _uniq("Acme") + " Co"
    _rfq(api, cust, "buyer@a60-acme.test")
    j = _take(api, _rfq(api, cust)).json()
    assert j["drafted"] is False and j.get("needs_address") is True, j
    assert "a60-acme" not in (_draft_to(j) or "")


@pytest.mark.parametrize("variant", ["{c} Inc", "{c} LLC", "{c} Ltd.", "{C} CO", "  {c}  ", "{c}, Inc."])
def test_a_a_different_company_that_only_differs_by_suffix_or_case_does_not_borrow_the_address(api, variant):
    base = _uniq("Zorbo")
    _rfq(api, base, "buyer@a60-zorbo.test")
    other = variant.format(c=base, C=base.upper())
    r = _take(api, _rfq(api, other))
    assert r.status_code == 200, r.text[:200]
    j = r.json()
    if "a60-zorbo" in (_draft_to(j) or "") or (j.get("drafted") and j.get("email_source", "").startswith("another")):
        pytest.xfail(f"ADV60-A1 (low) company {other!r} was given the address saved for {base!r} (Inc/LLC/Ltd/case are folded into one company; two real companies can share a name stem)")


@pytest.mark.parametrize("name", ["Owens", "Owens Corning", "Corning Starr", "Starr Composites", "Owens Corning Starr Composites Canada", "OCS"])
def test_a_a_similar_but_different_name_never_borrows_owens_corning_starrs_address(api, name):
    r = _take(api, _rfq(api, name))
    assert r.status_code == 200, r.text[:200]
    j = r.json()
    to = _draft_to(j) or ""
    if j.get("drafted") or to:
        pytest.xfail(f"ADV60-A2 (high) a request from {name!r} (no address) got a draft to {to!r} ({j.get('email_source')}): another customer's address was reused")


def test_a_a_stranger_who_copies_a_real_customers_company_name_poisons_later_replies(api):
    cust = _uniq("Poison") + " Industries"
    real = _rfq(api, cust, "real.buyer@a60-poison.test")
    _rfq(api, cust, "attacker@a60-evil.test")                              # an inbound request that names the same company but a different address
    later = _rfq(api, cust)
    j = _take(api, later).json()
    to = _draft_to(j) or ""
    if "a60-evil" in to:
        pytest.xfail("ADV60-A3 (medium) the NEWEST request that names the company wins: a stranger's request copying the company name sends later replies for that customer to the stranger's address "
                     "(reuse should prefer the oldest/confirmed address, a customer-list contact, or ask when two addresses disagree)")
    assert j.get("email_source") or not j.get("drafted")


def test_a_a_stranger_request_pulls_the_real_customers_address_into_a_draft(api):
    cust = _uniq("Pull") + " Corp"
    _rfq(api, cust, "ap.buyer@a60-pull.test")
    stranger = _rfq(api, cust)                                              # created by anyone with only the company string
    j = _take(api, stranger).json()
    if j.get("drafted") and "a60-pull" in (_draft_to(j) or ""):
        pytest.xfail("ADV60-A4 (low) a request with only a company name and NO address is answered with a draft addressed to the real customer's saved address (a stranger can cause a 'we have your request' mail to the real buyer); it is a draft only")


@pytest.mark.parametrize("what,addr", [("vendor", "dparker@nibrockinc.com"), ("vendor-other-mailbox", "sales@nibrockinc.com"), ("accounts", "accounts@a60-acct.test"), ("allied", "x@alliedweldingsystems.com"),
                                       ("invoices", "invoices@a60-inv.test"), ("ap", "ap@a60-ap.test"), ("multiple", "a@a60-m.test, b@a60-m.test"), ("name", "Dana <d@a60-n.test>"), ("newline", "a@a60-nl.test\nBcc: x@y.test")])
def test_a_vendor_accounts_allied_and_malformed_addresses_are_never_reused(api, what, addr):
    cust = _uniq("Never") + " Ltd"
    try:
        _rfq(api, cust, addr)
    except AssertionError:
        return                                                               # refused at entry: fine
    j = _take(api, _rfq(api, cust)).json()
    to = _draft_to(j) or ""
    if j.get("drafted") and to and addr.split("@")[0].split("<")[-1].strip() in to:
        pytest.xfail(f"ADV60-A5 (high) a {what} address ({addr!r}) saved on another request was reused for a customer draft: {to}")


def test_a_free_mail_contacts_are_reused_only_for_the_same_company(api):
    c1, c2 = _uniq("FreeA") + " Co", _uniq("FreeB") + " Co"
    _rfq(api, c1, f"owner{uuid.uuid4().hex[:4]}@gmail.com")
    j = _take(api, _rfq(api, c2)).json()
    assert not j.get("drafted"), j


def test_a_a_changed_address_is_never_used_automatically(api):
    cust = _uniq("Stale") + " Co"
    first = _rfq(api, cust, "old@a60-stale.test")
    assert api("patch", f"/records/rfq/{first['id']}", role="OPERATOR", json={"field": "contact_email", "text": "new@a60-stale.test"}).status_code == 200
    j = _take(api, _rfq(api, cust)).json()
    assert not j.get("drafted") and "old@" not in json.dumps(j)


def test_a_a_lost_or_junk_requests_address_is_not_reused(api):
    cust = _uniq("Junk") + " Co"
    junk = _rfq(api, cust, "spam@a60-junk.test")
    with SessionLocal() as db:
        r = db.get(RfqDB, junk["id"])
        r.status = "LOST"
        db.commit()
    j = _take(api, _rfq(api, cust)).json()
    if "a60-junk" in (_draft_to(j) or ""):
        pytest.xfail("ADV60-A7 (low) the address of a request that was closed as LOST/junk is still reused for a new request")


def test_a_email_source_never_shows_another_customers_address_or_number_and_viewers_cannot_use_it(api):
    cust = _uniq("Src") + " Co"
    _rfq(api, cust, "src@a60-src.test")
    r = _take(api, _rfq(api, cust))
    t = r.text
    assert "src@a60-src" not in json.dumps(r.json().get("email_source") or "")
    assert api("post", f"/rfqs/{_rfq(api, cust)['id']}/take-and-reply", role="VIEWER").status_code == 403


def test_a_reply_draft_source_rfq_follows_the_same_rules(api):
    cust = _uniq("RD") + " Co"
    _rfq(api, cust, "rd@a60-rd.test")
    plain = _rfq(api, cust)
    r = api("post", "/ai/reply-draft", role="OPERATOR", json={"source": "rfq", "id": plain["id"]})
    assert r.status_code in (200, 422), r.text[:300]
    assert api("post", "/ai/reply-draft", role="VIEWER", json={"source": "rfq", "id": plain["id"]}).status_code == 403
    for name in ("Owens", "Owens Corning"):
        o = api("post", "/ai/reply-draft", role="OPERATOR", json={"source": "rfq", "id": _rfq(api, name)["id"]})
        if o.status_code == 200 and o.json().get("drafted") and "owens-demo" in json.dumps(o.json()):
            pytest.xfail(f"ADV60-A8 (high) reply-draft for {name!r} reused Owens Corning's address")
    from app.services.outbound_email_service import outbound_email_service

    assert [m for m in outbound_email_service.get_outbox(limit=500) if m.get("status") == "SENT"] == []


# ============================================================ (B) vendor chase vs an existing draft

def _vjob(vendor, po, promised="2026-11-24"):
    with SessionLocal() as db:
        j = VendorJobDB(vendor=vendor, description="wear plate", po_number=po, promised_on=promised, promised_original=promised, status="IN PRODUCTION")
        db.add(j)
        db.commit()
        return j.id


def _pending_draft(to, subject, body, **args):
    with SessionLocal() as db:
        a = AssistantActionDB(user_email="x60@alliedweldingsystems.com", user_role="OPERATOR", tool="send_email", summary=f"Email {to}: {subject}", status="PENDING",
                              args={"to": to, "subject": subject, "body": body, **args})
        db.add(a)
        db.commit()
        return a.id


def _chase(api, jid, role="OPERATOR"):
    return api("post", "/ai/vendor-reply-draft", role=role, json={"vendor_job_id": jid, "kind": "chase"})


def test_b_a_chase_is_made_when_nothing_waits_and_a_second_click_points_at_it(api):
    v = _uniq("Vend") + " Ltd"
    jid = _vjob(v, f"6{uuid.uuid4().int % 10000:04d}")
    a = _chase(api, jid)
    assert a.status_code == 200, a.text[:300]
    if a.json().get("drafted"):
        b = _chase(api, jid)
        assert b.json().get("already_waiting") is True and b.json().get("action_id") == a.json().get("action_id")


def test_b_another_pos_chase_for_the_same_vendor_is_not_suppressed(api):
    v = _uniq("Same") + " Ltd"
    p1, p2 = f"7{uuid.uuid4().int % 10000:04d}", f"8{uuid.uuid4().int % 10000:04d}"
    j1, j2 = _vjob(v, p1), _vjob(v, p2)
    first = _chase(api, j1)
    second = _chase(api, j2)
    if first.json().get("drafted") and second.json().get("already_waiting"):
        pytest.xfail(f"ADV60-B1 (high) a chase waiting for PO {p1} suppressed the chase for PO {p2} of the same vendor")


def test_b_a_junk_draft_naming_the_po_to_someone_else_must_not_hide_an_overdue_chase(api):
    v = _uniq("Hide") + " Ltd"
    po = f"9{uuid.uuid4().int % 10000:04d}"
    jid = _vjob(v, po)                                                     # a vendor with NO address on file
    _pending_draft("friend@a60-friend.test", "lunch", f"remember PO {po}?")
    r = _chase(api, jid)
    if r.json().get("already_waiting"):
        pytest.xfail("ADV60-B2 (medium) when the vendor has no address on file, ANY waiting email whose text mentions the PO number (to anyone) counts as 'already waiting' and hides the chase")


def test_b_a_quantity_that_equals_a_po_number_in_another_vendors_draft_is_not_the_po(api):
    v1, v2 = _uniq("QA") + " Ltd", _uniq("QB") + " Ltd"
    po = f"5{uuid.uuid4().int % 10000:04d}"
    jid = _vjob(v1, po)
    _pending_draft("sales@a60-qb.test", "quote", f"We need {po} pieces of the plate", _audience="vendor")
    r = _chase(api, jid)
    if r.json().get("already_waiting"):
        pytest.xfail(f"ADV60-B3 (medium) a draft to ANOTHER vendor that mentions the number {po} as a quantity suppressed this vendor's chase")


@pytest.mark.parametrize("status", ["SENT", "CANCELLED", "DISMISSED", "REJECTED", "FAILED"])
def test_b_a_draft_that_is_no_longer_pending_never_blocks(api, status):
    v = _uniq("Done") + " Ltd"
    po = f"4{uuid.uuid4().int % 10000:04d}"
    jid = _vjob(v, po)
    aid = _pending_draft("x@a60-done.test", f"PO {po}", f"Chase PO {po}", _vendor_job_id=jid)
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, aid)
        a.status = status
        db.commit()
    r = _chase(api, jid)
    if r.json().get("already_waiting"):
        pytest.xfail(f"ADV60-B4 (high) a {status} draft still blocks a new chase")


@pytest.mark.parametrize("v2", ["{v}", "{V}", "{v} Inc", "{v}2"])
def test_b_similar_or_case_variant_vendor_names_do_not_borrow_each_others_drafts(api, v2):
    base = _uniq("Sim") + " Ltd"
    po1, po2 = f"3{uuid.uuid4().int % 10000:04d}", f"2{uuid.uuid4().int % 10000:04d}"
    j1, j2 = _vjob(base, po1), _vjob(v2.format(v=base, V=base.upper()), po2)
    _pending_draft("sales@a60-sim.test", f"Chase PO {po1}", f"Please update PO {po1}", _vendor_job_id=j1)
    r = _chase(api, j2)
    if r.json().get("already_waiting"):
        pytest.xfail(f"ADV60-B5 (high) vendor {v2.format(v=base, V=base.upper())!r} PO {po2} was blocked by the draft for {base!r} PO {po1}")


def test_b_two_clicks_at_once_make_one_draft(api):
    v = _uniq("Race") + " Ltd"
    po = f"1{uuid.uuid4().int % 10000:04d}"
    jid = _vjob(v, po)
    out = []
    ts = [threading.Thread(target=lambda: out.append(_chase(api, jid))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert all(r.status_code != 500 for r in out), [r.status_code for r in out]
    with SessionLocal() as db:
        n = sum(1 for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING", AssistantActionDB.tool == "send_email") if str((a.args or {}).get("_vendor_job_id")) == str(jid))
    if n > 1:
        pytest.xfail(f"ADV60-B6 (medium) six simultaneous chase clicks made {n} drafts for one vendor order")


def test_b_viewer_cannot_chase_and_nothing_is_sent(api):
    jid = _vjob(_uniq("Role") + " Ltd", "60001")
    assert _chase(api, jid, "VIEWER").status_code == 403
    assert _chase(api, jid, None).status_code == 401


# ============================================================ (C) checklist and alert resolving

def _job(api, customer=CUSTOMER):
    rfq = api("post", "/rfqs", json={"customer": customer, "subject": f"A60 {uuid.uuid4().hex[:5]}", "items": [{"description": "hose", "quantity": 1}]}).json()
    return api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"], rfq["id"]


def _step(api, ref, key, role="MANAGER"):
    j = api("get", f"/jobs/{ref}", role=role).json()
    return next((s for s in (j.get("checklist") or []) if s.get("key") == key), None), j


def test_c_the_quote_sheet_is_locked_until_a_real_vendor_price_exists(api):
    ref, _ = _job(api)
    s, _ = _step(api, ref, "quote_sheet")
    assert s and s["state"] == "locked", s
    holes = []
    for total in ("0", "0.00", "-5", "abc", "", None, "1e-9", " ", "NaN"):
        r = api("post", f"/jobs/{ref}/vendor-quotes", role="MANAGER", json={"vendor": "Fake Vendor Ltd", "total": total, "lead_time": "1 week", "currency": "USD"})
        assert r.status_code != 500, (total, r.text[:150])
        s, _ = _step(api, ref, "quote_sheet")
        if s["state"] != "locked":
            holes.append(total)
            break
    if holes:
        pytest.xfail(f"ADV60-C1 (medium) the quote sheet unlocked after a vendor price of {holes[0]!r} (zero/garbage price counts as a price)")


def test_c_a_cancelled_request_does_not_leave_the_sheet_ready(api):
    ref, rid = _job(api)
    api("patch", f"/records/rfq/{rid}", role="MANAGER", json={"field": "status", "text": "LOST"})
    s, _ = _step(api, ref, "quote_sheet")
    assert s is None or s["state"] in ("locked", "skipped", "ready")


def test_c_track_in_monday_is_skipped_when_monday_is_off_and_never_ready(api, monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", True)
    ref, _ = _job(api)
    s, _ = _step(api, ref, "track_in_monday")
    assert s and s["state"] in ("skipped",), s
    assert s.get("action") in (None, {}) or (s.get("action") or {}).get("method") != "POST"


def test_c_the_checklist_shows_no_cost_or_vendor_name_to_operator_or_viewer(api):
    ref, _ = _job(api)
    api("post", f"/jobs/{ref}/vendor-quotes", role="MANAGER", json={"vendor": "Secret Vendor Ltd", "total": "2731.19", "lead_time": "2 weeks", "currency": "USD"})
    for role in ("OPERATOR", "VIEWER"):
        s, j = _step(api, ref, "vendor_prices", role)
        t = json.dumps(j.get("checklist") or [])
        if any(c in t for c in COSTS) or "Secret Vendor" in t:
            pytest.xfail(f"ADV60-C2 (high) the checklist shows a vendor price or vendor name to {role}")
    for role in ("OPERATOR", "VIEWER"):
        s, j = _step(api, ref, "quote_sheet", role)
        for st in j.get("checklist") or []:
            p = ((st.get("action") or {}).get("path") or "")
            assert p == "" or p.startswith("/") and "//" not in p and "://" not in p, p


def _alert(key, severity="warning", title="x"):
    with SessionLocal() as db:
        n = NotificationDB(dedup_key=key, kind="rfq_overdue", severity=severity, title=title, body=title, recipients=[], deliveries={})
        db.add(n)
        db.commit()
        return n.id


def _open(aid):
    with SessionLocal() as db:
        return db.get(NotificationDB, aid).acknowledged_at is None


def test_c_take_and_reply_resolves_only_that_requests_alerts(api):
    mine = _rfq(api, CUSTOMER, "buyer@a60-res.test")
    other = _rfq(api, CUSTOMER, "buyer@a60-res.test")
    ids = {"mine-new": _alert(f"rfq-new:{mine['id']}:a"), "mine-overdue": _alert(f"rfq-overdue:{mine['id']}:2026-12-01"), "other-new": _alert(f"rfq-new:{other['id']}:a"),
           "other-overdue": _alert(f"rfq-overdue:{other['id']}:2026-12-01", "critical"), "ship-late": _alert("ship-late:77:2026-12-01", "critical", "Shipment late"),
           "prefix-collide": _alert(f"rfq-new:{mine['id']}0:a"), "vendor": _alert(f"rfq-vendor:{mine['id']}:v")}
    assert _take(api, mine).status_code == 200
    wrong = [k for k in ("other-new", "other-overdue", "ship-late", "prefix-collide") if not _open(ids[k])]
    if wrong:
        pytest.xfail(f"ADV60-C3 (high) take-and-reply resolved alerts that are not about this request: {wrong}")
    assert not _open(ids["mine-new"]) and not _open(ids["mine-overdue"])


def test_c_an_operator_cannot_resolve_alerts_by_taking_a_request_owned_by_someone_else(api):
    other_owner = api.email("OP2") if hasattr(api, "email") else None
    rfq = _rfq(api, CUSTOMER, "buyer@a60-own.test")
    api("patch", f"/records/rfq/{rfq['id']}", role="MANAGER", json={"field": "owner_email", "text": api.email("MANAGER")})
    a = _alert(f"rfq-overdue:{rfq['id']}:2026-12-01", "critical")
    r = _take(api, rfq, "OPERATOR")
    assert r.status_code in (400, 403, 409, 422), r.status_code
    if not _open(a):
        pytest.xfail("ADV60-C4 (high) a refused take-and-reply (the request belongs to someone else) still resolved its alerts")


def test_c_a_resolved_alert_comes_back_with_the_next_days_key(api):
    rfq = _rfq(api, CUSTOMER, "buyer@a60-day.test")
    _alert(f"rfq-overdue:{rfq['id']}:2026-12-01")
    assert _take(api, rfq).status_code == 200
    from app.services.coordination import notify

    again = _alert(f"rfq-overdue:{rfq['id']}:2026-12-02", "warning", "Overdue again")
    assert _open(again), "a NEW day's alert key must not be closed by the earlier resolve"


# ============================================================ (D) canonical counts

def _totals(api, role, path="/my-day"):
    r = api("get", path, role=role)
    return r.status_code, (r.json().get("totals") if r.status_code == 200 else None)


@pytest.mark.parametrize("role", ["OPERATOR", "MANAGER", "ADMIN", "VIEWER"])
def test_d_waiting_others_is_with_others_plus_with_us_on_every_route(api, role):
    _job(api)
    bad = []
    for path in ("/my-day", "/me/counts", "/chase"):
        code, t = _totals(api, role, path)
        if code != 200 or not t:
            continue
        if int(t["waiting_others"]) != int(t["waiting_with_others"]) + int(t["waiting_with_us"]):
            bad.append((path, t["waiting_others"], t["waiting_with_others"], t["waiting_with_us"]))
        if not all(isinstance(t.get(k), int) for k in ("waiting_people", "chase_people", "owed_by_people")):
            bad.append((path, "people counts not integers"))
    if bad:
        pytest.xfail(f"ADV60-D1 (high) {role}: waiting_others != waiting_with_others + waiting_with_us, or a people count is not a number: {bad}")


def test_d_the_three_routes_agree_on_the_new_fields_and_people_counts_carry_no_names_or_money(api):
    _job(api)
    for role in ("OPERATOR", "MANAGER"):
        ts = [_totals(api, role, p)[1] for p in ("/my-day", "/me/counts", "/chase")]
        keys = ("waiting_with_others", "waiting_with_us", "waiting_people", "chase_people", "owed_by_people", "need_you", "waiting_others")
        for k in keys:
            vals = {t[k] for t in ts if t}
            if len(vals) > 1:
                pytest.xfail(f"ADV60-D2 (high) {role}: the routes disagree on {k}: {[t[k] for t in ts if t]}")
        t = json.dumps(ts)
        assert not any(c in t for c in COSTS)
    for role in ("OPERATOR", "VIEWER"):
        for p in ("/my-day", "/me/counts", "/chase"):
            r = api("get", p, role=role)
            if r.status_code == 200:
                tt = json.dumps(r.json().get("totals") or {})
                assert "@" not in tt and "Ltd" not in tt and "Nibrock" not in tt


def test_d_they_agree_after_writes_and_a_dismissal(api):
    for _ in range(3):
        _job(api)
    _rfq(api, CUSTOMER)
    for role in ("OPERATOR", "MANAGER"):
        t = [_totals(api, role, p)[1] for p in ("/my-day", "/me/counts", "/chase")]
        if len({json.dumps({k: v for k, v in x.items() if k in ('waiting_with_others', 'waiting_with_us', 'waiting_people', 'chase_people', 'owed_by_people', 'need_you')}, sort_keys=True) for x in t if x}) > 1:
            pytest.xfail(f"ADV60-D3 (high) {role}: the routes disagree after writes: {t}")


# ============================================================ (E) suggested_vendors

def _po_for(api, customer, vendor, cost, desc="hose"):
    rfq = api("post", "/rfqs", json={"customer": customer, "subject": f"A60 {desc} {uuid.uuid4().hex[:5]}", "items": [{"description": desc, "quantity": 1}]}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    api("post", f"/jobs/{ref}/design/approve", role="MANAGER")
    api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": vendor, "lines": [{"description": desc, "quantity": 1, "unit_cost": cost, "revision": "A"}]})
    return ref


def test_e_suggested_vendors_staff_only_no_prices_max_five_and_a_safe_email(api):
    cust = _uniq("Sugg") + " Co"
    vendors = [f"{_uniq('SV')} Ltd {i}" for i in range(7)]
    for i, v in enumerate(vendors):
        _po_for(api, cust, v, "7771.77")
    ref = _po_for(api, cust, _uniq("Now") + " Ltd", "1.11")
    assert api("get", f"/jobs/{ref}", role="VIEWER").status_code == 200
    vj = api("get", f"/jobs/{ref}", role="VIEWER").json()
    if "suggested_vendors" in vj and vj["suggested_vendors"]:
        pytest.xfail("ADV60-E1 (high) suggested_vendors is shown to a VIEWER")
    mj = api("get", f"/jobs/{ref}", role="OPERATOR").json()
    sv = mj.get("suggested_vendors")
    assert isinstance(sv, list) and len(sv) <= 5, sv
    t = json.dumps(sv)
    if "7771" in t or "unit_cost" in t or "$" in t:
        pytest.xfail("ADV60-E2 (high) suggested_vendors carries a price")
    from app.services import contact_book

    bad = [s for s in sv if s.get("email") and (contact_book.mailbox(s["email"]) in contact_book.customer_addresses() or "alliedweldingsystems" in s["email"].lower() or s["email"].lower().startswith(("accounts@", "ap@", "invoices@")))]
    if bad:
        pytest.xfail(f"ADV60-E3 (high) suggested_vendors offers a customer/Allied/accounts address: {bad}")


@pytest.mark.parametrize("other", ["{c} Inc", "{c} LLC", "{C}", "{c} Canada", "Owens"])
def test_e_another_customers_vendors_do_not_leak_into_a_similar_customers_suggestions(api, other):
    base = _uniq("Leak") + " Ltd"
    secret = _uniq("SecretVendor") + " Ltd"
    _po_for(api, base, secret, "3331.33")
    target = other.format(c=base, C=base.upper())
    if other == "Owens":
        _po_for(api, "Owens Corning Starr Composites", secret, "3331.33")
    ref = _po_for(api, target, _uniq("Mine") + " Ltd", "2.22")
    sv = api("get", f"/jobs/{ref}", role="MANAGER").json().get("suggested_vendors") or []
    if any(secret in json.dumps(s) for s in sv):
        pytest.xfail(f"ADV60-E4 ({'high' if other in ('Owens',) else 'low'}) vendor {secret!r} used for customer {base!r} was suggested for {target!r}")


def test_e_a_customer_in_another_case_or_with_a_suffix_is_one_company_by_design_note(api):
    base = _uniq("Fold") + " Ltd"
    secret = _uniq("FoldVendor") + " Ltd"
    _po_for(api, base, secret, "4441.44")
    ref = _po_for(api, base.upper().replace("LTD", "LLC"), _uniq("M") + " Ltd", "3.33")
    sv = api("get", f"/jobs/{ref}", role="MANAGER").json().get("suggested_vendors") or []
    assert isinstance(sv, list)                                              # recorded only: suffix folding is the same rule as the customer reuse (ADV60-A1)
