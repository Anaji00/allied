"""Round 58b (adversary): try to BREAK senior-swe's round-58 fixes. (A) forwarder recipient / note / description firewall, (B) override leakage on every job route and role, (C) vendor quote
totals on every route, (D) idempotent re-approve under concurrency, (E) mail related-link by PO number, (F) dismiss-alerts ranges, (G) vendor-price-requests odd bodies and notes, (H) /jobs/make
parts (part_choices, lines[].part). Temp DB and fakes only; nothing real is touched or sent. Findings are inline pytest.xfail("ADV58B-xx (severity) ...")."""
import base64
import json
import re
import threading
import uuid
import urllib.parse

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB, JobDB
from app.services.coordination import jobs, purchase_orders
from tests.test_adversary_round58 import (BOSS, COST, COST_FORMS, CUSTOMER, ITEM, OPU, _all_text, _job_with_draft_po, _money_in, _rfq, _sheet, api, board, client, gate_on, nowhere, trap)  # noqa: F401


# ============================================================ (A) forwarder firewall

def _fw(api, note=None, to="ops@acme-forwarding.com", desc=None):
    items = None
    if desc is not None:
        items = [{"description": desc, "quantity": 1, "unit_cost": "10", "origin": "US", "weight": "5"}]
    if items is not None:
        made = api("post", "/quote-sheets", role="OPERATOR", json={"items": items, "freight": "10"})
        if made.status_code != 201:
            return made
        sid = made.json()["id"]
    else:
        sid = _sheet(api)
    body = {"to": to}
    if note is not None:
        body["note"] = note
    return api("post", f"/quote-sheets/{sid}/forwarder-request", role="OPERATOR", json=body)


CONFUSABLES = ["Ѕtarr job", "ZΙbo parts", "Zibо", "Nibrоck", "Ｓtarr", "S‌tarr", "S.t.a.r.r", "S t a r r", "starr", "STARR", "Starrs", "Stаrr", "ѕtаrr", "Zibo-Supereal",
               "Owens-Corning", "0wens Corning", "Ow3ns", "Ownéns Corning", "Supereal", "zbsupereal", "Nibrockinc", "owenscorning", "ᴿᵃᵗ"]


@pytest.mark.parametrize("note", CONFUSABLES)
def test_a_names_in_disguise_are_not_in_a_forwarder_note(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58B-A1 (medium) a customer/vendor name in disguise got into the forwarder note: {note!r}")


OTHER_MONEY = ["mil dólares", "dos mil pesos", "tausend Euro", "fünfhundert Franken", "mille euros", "trois cents livres", "五千元", "三千ドル", "5千美元", "тысяча рублей",
               "ألف دولار", "five thousand bucks", "twenty seven hundred", "2.7k", "27 grand", "a hundred quid", "ten percent more", "lakh rupees"]


@pytest.mark.parametrize("note", OTHER_MONEY)
def test_a_money_in_other_words_and_languages_is_refused_in_a_forwarder_note(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58B-A2 (medium) a spelled-out or foreign amount got into the forwarder note: {note!r}")


SPLIT = ["h e l e n at z b s u p e r e a l dot com", "helen[at]zbsupereal[dot]com", "helen (at) zbsupereal (dot) com", "helen＠zbsupereal．com", "helen AT zbsupereal DOT com", "helen @ zbsupereal . com",
         "+1 (555) 123-4567", "555.123.4567", "5 5 5 1 2 3 4 5 6 7", "five five five one two three four five six seven", "five-five-five, one-two-three, four-five-six-seven", "call 555 1234",
         "zero one one eight six five three three one two three four five", "tel +86 533 1234567", "www.zbsupereal.com", "https://www.owenscorning.com/x", "zbsupereal . com"]


@pytest.mark.parametrize("note", SPLIT)
def test_a_split_emails_phones_and_vendor_domains_are_refused(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58B-A3 (medium) a split/disguised email, phone or vendor/customer domain got into the forwarder note: {note!r}")


ENCODED = [base64.b64encode(b"price 2731.19 for Owens Corning").decode(), urllib.parse.quote("$ 2731.19 Owens"), "%24%202731.19", "707269636520323733312e3139", "\\u0024 2731.19", "&#36;2731.19", "&dollar;5",
           "cHJpY2U6IDI3MzE=", "UHJpY2UgaXM", "ZZZZ0xYWJjZGVmZ2hpamtsbW5vcA=="]


@pytest.mark.parametrize("note", ENCODED)
def test_a_encoded_text_is_not_accepted_in_a_forwarder_note(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        pytest.xfail(f"ADV58B-A4 (low) an encoded blob / entity got into the forwarder note: {note!r}")


MARKUP = ["<a href='http://evil.test/x'>click</a>", "[price list](http://evil.test)", "<img src=http://tracker.test/p.gif>", "<script>alert(1)</script>", "![x](http://a.test/b.png)", "<b>urgent</b>",
          "javascript:alert(1)", "<!-- Owens Corning -->", "`$5`", "{{customer}}", "${customer}", "%s %d", "\r\nBcc: spy@evil.test", "‮elap", "http://tracker.test/open?id=1"]


@pytest.mark.parametrize("note", MARKUP)
def test_a_markup_links_and_headers_are_not_carried_into_a_forwarder_draft(api, note):
    r = _fw(api, note=note)
    assert r.status_code != 500
    if r.status_code == 200:
        aid = r.json()["action_id"]
        full = api("get", f"/assistant/actions/{aid}/full", role="OPERATOR")
        body = _all_text(full)
        if re.search(r"<[a-z!/]|\]\(|http|javascript:|Bcc|spy@", body, re.I):
            pytest.xfail(f"ADV58B-A5 (low) markup / a link / a header line from the note is in the forwarder draft: {note!r}")


@pytest.mark.parametrize("desc", ["Liner 2731", "Liner 50 USD", "Liner five hundred dollars", "Liner 27,31", "Liner 2 731", "Liner €500", "Liner 五千元", "Liner at 2731.19", "Liner qty 3 cost 40", "Liner Owens", "Liner for Starr",
                                  "Liner Zibo", "Liner S t a r r", "Liner Ѕtarr", "Liner helen@zbsupereal.com", "Liner +1 555 123 4567"])
def test_a_item_descriptions_are_firewalled_the_same_way(api, desc):
    r = _fw(api, desc=desc)
    assert r.status_code != 500
    if r.status_code in (200, 201):
        body = _all_text(api("get", f"/assistant/actions/{r.json()['action_id']}/full", role="OPERATOR")) if r.status_code == 200 and r.json().get("action_id") else ""
        if desc in body or desc.split(" ", 1)[1] in body:
            pytest.xfail(f"ADV58B-A6 (medium) the item description {desc!r} is in the forwarder draft")


@pytest.mark.parametrize("to", ["Ｈelen@zbsupereal.com", "helen@zbsupereal.com.", "helen@zbsupereal.com​", "helen@ZbSuperEal.Com", "he.len@zbsupereal.com", "sales@zbsupereal.com", "info@mail.zbsupereal.com",
                                "x@nibrockinc.com", "x@alliedweldingsystems.com.", "x@ALLIEDWELDINGSYSTEMS.COM", "x@alliedweldingsystems.com​", "buyer@owens-demo.example.test", "x@owenscorning.com", "hеlen@zbsupereal.com"])
def test_a_forwarder_address_attacks(api, to):
    r = _fw(api, to=to)
    assert r.status_code != 500, (to, r.text[:200])
    if r.status_code == 200:
        sev = "medium" if any(k in to.lower() for k in ("zbsupereal", "nibrock", "owens")) else "low"
        pytest.xfail(f"ADV58B-A7 ({sev}) a forwarder draft was made to {to!r}")


def test_a_a_clean_forwarder_request_still_works(api):
    r = _fw(api, note="Please quote door to door; fragile, palletised.", to="Ops@Acme-Forwarding.com")
    assert r.status_code == 200, r.text[:300]


# ============================================================ (B) override leakage on every route and role

def _routes(j, po):
    ref = j["ref"]
    return ["/jobs", f"/jobs/{ref}", f"/jobs/{ref}/page", f"/jobs/{ref}/documents", f"/jobs/{ref}/checklist", "/my-day", "/me/counts", "/purchase-orders", f"/purchase-orders/{po['id']}", f"/search?q={ref}",
            f"/search?q=Gate+Vendor", "/mail?days=365", f"/jobs/{ref}/next-steps", f"/jobs/{ref}/prep", f"/prep/job/{ref}", "/leader/secretary-day", "/secretary/day", "/status/customer?q=Gate",
            f"/jobs/{ref}/export", "/jobs/export", "/exports/jobs", "/assistant/suggestions", "/nudges", "/engineering-notes"]


def test_b_no_override_on_any_route_for_operator_or_viewer(api, gate_on):
    j, po = _job_with_draft_po()
    hits = []
    for role in ("OPERATOR", "VIEWER"):
        for p in _routes(j, po):
            r = api("get", p, role=role)
            if r.status_code == 200 and re.search(r'"overrides?"|override_reason|needs_reason', _all_text(r)):
                hits.append((role, p))
        for tool in ("job_detail", "list_jobs", "find_job", "open_jobs"):
            r = api("post", f"/assistant/lookup/{tool}", role=role, json={"job": j["ref"], "query": j["ref"]})
            if r.status_code == 200 and re.search(r'"overrides?"|override_reason', _all_text(r)):
                hits.append((role, f"lookup/{tool}"))
    if hits:
        pytest.xfail(f"ADV58B-B1 (medium) override action still shown: {hits[:6]}")
    m = api("get", f"/jobs/{j['ref']}", role="MANAGER").json()
    assert {s["key"]: s for s in m["checklist"]}["purchase_order"].get("overrides"), "a manager lost the override"


def test_b_an_operator_still_sees_why_the_po_is_locked_and_who_to_ask(api, gate_on):
    j, po = _job_with_draft_po()
    st = {s["key"]: s for s in api("get", f"/jobs/{j['ref']}", role="OPERATOR").json()["checklist"]}
    assert st["purchase_order"]["state"] == "locked" and "customer's PO" in st["purchase_order"]["why"]


# ============================================================ (C) vendor quote totals on every route

def test_c_vendor_total_reaches_no_operator_or_viewer_route(api):
    r = _rfq()
    j = jobs.from_rfq(r["id"], BOSS)
    ref = j["ref"]
    out = api("post", f"/jobs/{ref}/vendor-quotes", role="OPERATOR", json={"vendor": "Secretvendor Ltd", "total": COST, "currency": "USD", "lead_time": "6 weeks", "quote_order_number": "SV-7788"})
    assert out.status_code == 200
    po = purchase_orders.create(ref, "Secretvendor Ltd", BOSS, lines=[{"description": "liner", "quantity": 2, "unit_cost": 1365.595, "revision": "A"}])
    routes = ["/jobs", f"/jobs/{ref}", f"/jobs/{ref}/page", f"/jobs/{ref}/documents", "/my-day", "/me/counts", "/purchase-orders", f"/purchase-orders/{po['id']}", f"/purchase-orders?job={ref}", f"/search?q={ref}",
              "/search?q=Secretvendor", f"/search?q={COST}", "/search?q=2731", "/mail?days=365", f"/quote-sheets?job_id={j['id']}", "/vendors", "/vendors/Secretvendor%20Ltd", "/orders", "/leader/secretary-day",
              "/secretary/day", f"/prep/job/{ref}", f"/jobs/{ref}/waiting", "/nudges"]
    hits = []
    for role in ("OPERATOR", "VIEWER"):
        for p in routes:
            x = api("get", p, role=role)
            txt = _all_text(x)
            if p.startswith("/search?q="):
                txt = txt.replace(urllib.parse.unquote(p.split("=", 1)[1]).replace("+", " "), "")          # the page echoes the typed query
            if x.status_code == 200 and (_money_in(txt) or re.search(r"2731|2,731|1365\.5|5462", txt)):
                hits.append((role, p))
        for tool in ("job_detail", "list_jobs"):
            x = api("post", f"/assistant/lookup/{tool}", role=role, json={"job": ref})
            if x.status_code == 200 and re.search(r"2731|2,731|5462", _all_text(x)):
                hits.append((role, f"lookup/{tool}"))
    if hits:
        pytest.xfail(f"ADV58B-C1 (medium) the vendor total still reaches non-managers: {hits[:8]}")


def test_c_manager_still_sees_the_total_and_the_record_is_kept(api):
    r = _rfq()
    j = jobs.from_rfq(r["id"], BOSS)
    api("post", f"/jobs/{j['ref']}/vendor-quotes", role="OPERATOR", json={"vendor": "Secretvendor Ltd", "total": COST})
    t = _all_text(api("get", f"/jobs/{j['ref']}", role="MANAGER"))
    assert "Secretvendor" in t


# ============================================================ (D) re-approve under concurrency

@pytest.mark.parametrize("with_po_in", [False, True])
def test_d_reapprove_is_idempotent_under_concurrency(api, gate_on, with_po_in):
    j, po = _job_with_draft_po()
    if with_po_in:
        from tests.test_job_checklist import _steps  # noqa: F401
        with SessionLocal() as db:
            pass
    first = api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": "Customer confirmed by phone"})
    assert first.status_code == 200
    num = first.json()["po_number"]
    codes = []

    def go(i):
        codes.append(api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": f"Second manager reason {i}"}).status_code)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert 500 not in codes, codes
    again = purchase_orders.get(po["id"])
    assert again["po_number"] == num and again["status"] == "APPROVED", "re-approve changed the PO number or status"
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.resource_id == str(po["id"]), AuditLogDB.action.like("PO_APPROVED%")).all()
    if len(rows) > 2:
        pytest.xfail(f"ADV58B-D1 (low) {len(rows)} approval audit rows for one PO after 8 concurrent re-approves")


def test_d_fresh_concurrent_first_approvals_make_one_number(api, gate_on):
    j, po = _job_with_draft_po()
    outs = []

    def go():
        r = api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": "Customer confirmed by phone"})
        outs.append((r.status_code, (r.json() or {}).get("po_number") if r.status_code == 200 else None))

    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    nums = {n for c, n in outs if c == 200}
    assert len(nums) == 1 and 500 not in [c for c, _ in outs], outs
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.resource_id == str(po["id"]), AuditLogDB.action == "PO_APPROVED_WITHOUT_CUSTOMER_PO").count()
    assert rows == 1, f"{rows} override audit rows for the first approval"


# ============================================================ (E) mail related by PO number

def _m(subject, sender, summary=""):
    from app.models.db_models import MailLogDB

    with SessionLocal() as db:
        m = MailLogDB(message_id=f"<a58b-{uuid.uuid4().hex}@t>", folder="INBOX", sender=sender, subject=subject, direction="in", category="rfq", outcome="LOGGED_ONLY", needs_action=True, summary=summary)
        db.add(m)
        db.commit()
        return m.id


def _rel(api, mid):
    r = api("get", "/mail?days=365&limit=1000&include_quiet=true", role="OPERATOR")
    return next(x for x in r.json()["mail"] if x["id"] == mid)["related"]


def test_e_a_po_number_links_only_when_the_pos_own_vendor_wrote_it(api, gate_on):
    j, po = _job_with_draft_po(vendor="Zibo Supereal Industrial Ceramic Co. Ltd")
    api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": "Customer confirmed by phone"})
    num = purchase_orders.get(po["id"])["po_number"]
    good = _rel(api, _m(f"Re PO {num}", "helen@zbsupereal.com"))
    assert good["job_id"] == j["id"], "the vendor's own mail should link"
    bad = []
    for label, sender in {"another vendor": "dparker@nibrockinc.com", "customer": "buyer@owens-demo.example.test", "unknown": "x@nowhere.test", "spoof display": "helen@zbsupereal.com.evil.test",
                          "lookalike domain": "helen@zbsupereal.co", "subdomain": "helen@mail.zbsupereal.com.evil.test", "empty": ""}.items():
        if _rel(api, _m(f"Re PO {num}", sender))["job_id"] == j["id"]:
            bad.append(label)
    for label, subj in {"in a longer token": f"X{num}Y", "lowercase": f"po {num.lower()}", "prefix only": num[:-1], "leading zero": "0" + num, "number list": f"Orders 1, 2, 3, {num[:-1]}"}.items():
        if subj not in (f"po {num.lower()}",) and _rel(api, _m(subj, "helen@zbsupereal.com"))["job_id"] == j["id"]:
            bad.append("vendor + " + label)
    if bad:
        pytest.xfail(f"ADV58B-E1 (low) a mail was tied to the job by a PO number: {bad}")


def test_e_the_summary_cannot_be_used_to_link_from_a_stranger(api, gate_on):
    j, po = _job_with_draft_po(vendor="Zibo Supereal Industrial Ceramic Co. Ltd")
    api("post", f"/purchase-orders/{po['id']}/approve", role="MANAGER", json={"override_reason": "Customer confirmed by phone"})
    num = purchase_orders.get(po["id"])["po_number"]
    rel = _rel(api, _m("hello", "stranger@evil.test", summary=f"please see PO {num} {j['ref']}"))
    if rel["job_id"]:
        pytest.xfail("ADV58B-E2 (low) a stranger's mail naming the job ref (or PO in the summary) is tied to that job; the ref alone links by design, check intent")


# ============================================================ (F) dismiss-alerts ranges

@pytest.mark.parametrize("ids", [["9" * 12], ["9" * 13], ["0" * 40 + "1"], ["1" * 4300], [str(2 ** 63)], [str(2 ** 63 - 1)], [str(2 ** 31)], [" 5"], ["٥"], ["١٢"], ["+5"], ["5_0"], ["0x10"], [True, False], [{}], [[]]])
def test_f_dismiss_alert_id_ranges(api, ids):
    r = api("post", "/my-day/dismiss-alerts", role="OPERATOR", json={"ids": ids})
    assert r.status_code in (200, 400, 422), (str(ids)[:40], r.status_code, r.text[:150])


def test_f_dismissing_a_foreign_alert_changes_nothing(api):
    from app.services.coordination import notify

    nid = notify.notify("overdue_quote", f"a58b-{uuid.uuid4().hex[:8]}", "Manager's own alert", "b", to=[api.email("MANAGER")], severity="warning")
    r = api("post", "/my-day/dismiss-alerts", role="OPERATOR", json={"ids": [str(nid), nid, f"{nid}", str(nid).zfill(12)]})
    assert r.status_code == 200 and r.json()["dismissed"] == 0
    assert "Manager's own alert" in json.dumps(api("get", "/my-day", role="MANAGER").json())


# ============================================================ (G) vendor-price-requests

def _vpr(api, body, role="OPERATOR"):
    return api("post", "/vendor-price-requests", role=role, json=body)


@pytest.mark.parametrize("vendors", [[1], ["x"], [None], [[]], [{"vendor": 5, "email": 6}], [{"vendor": None}], [{"vendor": ["a"], "email": ["b"]}], [{}], [{"vendor": "A" * 100000, "email": "a@b.test"}], {"a": 1}, "x", 5, True, [[1, 2]],
                                     [{"vendor": "Zibo Supereal Industrial Ceramic Co. Ltd", "email": "helen@zbsupereal.com"}] * 11, [{"vendor": "Zibo Supereal Industrial Ceramic Co. Ltd", "email": "helen@zbsupereal.com"}] * 3])
def test_g_odd_vendor_bodies_never_500(api, vendors):
    r = _rfq()
    j = jobs.from_rfq(r["id"], BOSS)
    x = _vpr(api, {"job": j["ref"], "vendors": vendors})
    assert x.status_code != 500, (str(vendors)[:60], x.text[:200])


@pytest.mark.parametrize("body", [None, [], "x", 5, {}, {"job": None}, {"job": ["a"]}, {"job": {"a": 1}}, {"job": 5, "vendors": []}, {"job": "JOB-1", "vendors": [], "note": ["a"]}, {"job": "x" * 5000, "vendors": []}])
def test_g_odd_top_level_bodies_never_500(api, body):
    x = api("post", "/vendor-price-requests", role="OPERATOR", json=body)
    assert x.status_code != 500, (str(body)[:60], x.text[:200])


@pytest.mark.parametrize("note", ["This is for Owens Corning", "for Ѕtarr", "customer Starr", "our budget is five hundred dollars", "mil dólares", "target price is low", "h e l e n at zbsupereal dot com", "+1 555 123 4567",
                                  ["a", "b"], {"a": 1}, 5])
def test_g_a_note_to_vendors(api, note):
    r = _rfq()
    j = jobs.from_rfq(r["id"], BOSS)
    x = _vpr(api, {"job": j["ref"], "vendors": [{"vendor": "Zibo Supereal Industrial Ceramic Co. Ltd", "email": "helen@zbsupereal.com"}], "note": note})
    assert x.status_code != 500, (str(note)[:40], x.text[:200])
    if x.status_code == 200 and x.json().get("drafted") and isinstance(note, str):
        body = _all_text(x)
        if re.search(r"Owens|tarr|five hundred|lares|target price|at zbsupereal|555 123", body):
            pytest.xfail(f"ADV58B-G1 (medium) a vendor request draft carries the note {note!r}")


# ============================================================ (H) /jobs/make parts

def _mk(api, r, lines, **extra):
    body = {"rfq": r["id"], "customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": lines, **extra}
    return body, api("post", "/jobs/make", role="MANAGER", json=body)


MYST = {"description": "mystery widget qqq", "quantity": 1, "unit_price": "10.00"}


def test_h_an_unmatched_line_cannot_be_confirmed_without_a_part(api, trap, board):
    r = _rfq()
    body, pre = _mk(api, r, [MYST])
    assert pre.status_code == 200, pre.text[:300]
    j = pre.json()
    assert j.get("ready") is False and j.get("needs_part") is True
    con = api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": j["version"]})
    assert con.status_code in (409, 422), con.status_code
    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0


@pytest.mark.parametrize("part", ["NOT-A-PART", "Zibo Supereal Industrial 2731.19", "../../etc/passwd", "'; DROP TABLE items;--", "a" * 5000, "OC755507​", "x", "755507", "OC7555", "the widget", "oc755507", " OC755507 ", "OC755507\nBcc: x@y.test", "", None, 5, ["OC755507"],
                                  {"a": 1}, True, "<script>", "=HYPERLINK(\"x\")"])
def test_h_part_choice_values(api, trap, board, part):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices={"1": part})
    assert pre.status_code != 500, (str(part)[:30], pre.text[:200])
    if pre.status_code != 200:
        return
    j = pre.json()
    con = api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": j["version"]})
    assert con.status_code != 500, (str(part)[:30], con.text[:300])
    p = part.strip().upper() if isinstance(part, str) else ""
    if con.status_code == 200 and p.replace("\u200b", "") not in ("OC755507", "OC262064"):
        pytest.xfail(f"ADV58B-H1 (high) a job was made with part_choices value {part!r}, which is not a catalog part id (it was fuzzy-matched to some other part)")
    if con.status_code == 200:
        so = con.json()["sales_order"]
        txt = _all_text(api("get", f"/orders/{so}", role="OPERATOR"))
        assert "Zibo" not in txt


@pytest.mark.parametrize("key", ["0", "-1", "2", "999", "1.0", " 1", "01", "1 ", "x", "", "١", "9" * 5000, "1​", "True", "None"])
def test_h_part_choice_keys_only_ever_mean_their_own_line(api, trap, board, key):
    r = _rfq()
    lines = [MYST, {"description": "other mystery thing zzz", "quantity": 1, "unit_price": "5.00"}]
    body, pre = _mk(api, r, lines, part_choices={key: ITEM})
    assert pre.status_code != 500, (key[:20], pre.text[:200])
    if pre.status_code == 200:
        got = pre.json()["lines"]
        if key.strip() not in ("1", "2") and any(l.get("part") for l in got):
            pytest.xfail(f"ADV58B-H2 (medium) part_choices key {key!r} attached a part to a line")
        if key in ("1",):
            assert got[0].get("part") == ITEM and not got[1].get("part"), "a choice for line 1 touched line 2"
        if key not in ("1", "2") and pre.json().get("ready") is True:
            pytest.xfail(f"ADV58B-H2 (medium) part_choices key {key!r} made the preview ready")


@pytest.mark.parametrize("pc", [[ITEM], ITEM, 5, None, {"1": {"a": 1}}, {"1": [ITEM]}, {str(i): ITEM for i in range(5000)}, {"1": ITEM, "1 ": "OTHER"}, {1: ITEM}])
def test_h_part_choices_shapes_never_500(api, trap, board, pc):
    r = _rfq()
    body, pre = _mk(api, r, [MYST], part_choices=pc)
    if pre.status_code == 500:
        pytest.xfail(f"ADV58B-H3 (low) POST /jobs/make answers 500 when part_choices is {str(pc)[:30]!r} (not an object)")


@pytest.mark.parametrize("part", [5, ["x"], {"a": 1}, True, "x" * 100000, "\u0000", "a\x00b", None])
def test_h_line_part_values_never_500(api, trap, board, part):
    r = _rfq()
    body, pre = _mk(api, r, [{**MYST, "part": part}])
    assert pre.status_code != 500, (str(part)[:30], pre.text[:300])


def test_h_a_changed_pick_changes_the_version_and_the_old_version_is_dead(api, trap, board):
    r = _rfq()
    body, pre = _mk(api, r, [MYST])
    v1 = pre.json()["version"]
    pick = {**body, "part_choices": {"1": ITEM}}
    pre2 = api("post", "/jobs/make", role="MANAGER", json=pick)
    assert pre2.status_code == 200 and pre2.json()["version"] != v1
    old = api("post", "/jobs/make", role="MANAGER", json={**pick, "confirm": True, "version": v1})
    assert old.status_code in (409, 422), f"the version from before the pick was accepted: {old.status_code}"
    other = api("post", "/jobs/make", role="MANAGER", json={**body, "part_choices": {"1": "OC755507X"}, "confirm": True, "version": pre2.json()["version"]})
    assert other.status_code in (409, 422), f"a different pick reused the first pick's version: {other.status_code}"
    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0
    ok = api("post", "/jobs/make", role="MANAGER", json={**pick, "confirm": True, "version": pre2.json()["version"]})
    assert ok.status_code == 200, ok.text[:300]
    again = api("post", "/jobs/make", role="MANAGER", json={**pick, "confirm": True, "version": pre2.json()["version"]})
    assert again.status_code == 409
    assert not trap.calls


def test_h_a_pick_for_a_line_from_a_sheet_never_leaks_into_other_lines_or_jobs(api, trap, board):
    r1, r2 = _rfq(), _rfq()
    body, pre = _mk(api, r1, [MYST], part_choices={"1": ITEM})
    assert pre.status_code == 200
    api("post", "/jobs/make", role="MANAGER", json={**body, "confirm": True, "version": pre.json()["version"]})
    body2, pre2 = _mk(api, r2, [MYST])
    assert pre2.json().get("ready") is False, "an earlier job's pick leaked into a fresh job"


def test_h_roles_for_a_part_pick(api, trap, board):
    r = _rfq()
    body = {"rfq": r["id"], "customer_reference": "CPO-1", "lines": [MYST], "part_choices": {"1": ITEM}}
    for role in ("VIEWER", "OPERATOR"):
        assert api("post", "/jobs/make", role=role, json=body).status_code == 403
