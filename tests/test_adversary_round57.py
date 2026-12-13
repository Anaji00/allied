"""Round 57 (adversary), on the final tree. Files senior-swe or others changed since the last green run: (A) nudges.py (named senders, outside recipients, money / customer words, limits, practice),
(B) search.py (what a viewer or operator can find by probing: board cells, staff directory, comments with money), (C) sage_import.py (roles, formula names, a vendor or customer list that skips the
add-vendor / promote rules, odd files), (D) billing_queue.py, gates.py, eng_notes.py (roles and money), (E) my_day / counts shape and money for operators.
Temp DB and fakes only (the master lists are temporary copies); the monday client is a trap; nothing real is touched or sent (mail and text senders are replaced by recorders).
Findings are inline pytest.xfail("ADV57-xx (severity) ...") so a fixed hole turns into a plain pass."""
import io
import json
import re
import smtplib
import socket
import threading
import time
import uuid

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


class Out:
    """Records what a nudge tried to send (nothing leaves the machine)."""
    email, sms = [], []


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))
    from app.services.coordination import notify

    Out.email, Out.sms = [], []
    monkeypatch.setattr(notify, "_email", lambda addr, n, url: (Out.email.append((addr, n.get("title"))) or "recorded"))
    monkeypatch.setattr(notify, "_sms", lambda phone, n, url: (Out.sms.append((phone, n.get("title"))) or "recorded"))
    monkeypatch.setattr(notify, "_deliver", lambda nid: None)
    from app.services import nudges

    nudges._sent_at.clear()
    nudges._pair_at.clear()                                   # every test starts with fresh rate counters (the limit itself is tested in test_a_the_limits_hold)


@pytest.fixture(scope="module")
def client():
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def api(auth_enforced, client):
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a57-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a57-{role.lower()}-{TAG}@alliedweldingsystems.com"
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


def _money_in(text):
    return [f for f in COST_FORMS if f in text]


def test_the_master_lists_are_the_temporary_copies():
    for p in (settings.MASTER_VENDORS_PATH, settings.MASTER_CUSTOMERS_PATH):
        assert "allied_tests_" in str(p), p


# ============================================================ (A) nudges

def _staff_user(api, tag):
    email = f"a57-{tag}-{uuid.uuid4().hex[:5]}@alliedweldingsystems.com"
    r = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": "Str0ng-pass-1!", "full_name": f"Person {tag}", "role": "OPERATOR"})
    assert r.status_code in (200, 201), r.text[:200]
    return email


def _nudge(api, to, message="Please look at job JOB-1.", role="ADMIN", **kw):
    return api("post", "/nudges", role=role, json={"to": to if isinstance(to, list) else [to], "message": message, "channels": ["app"], **kw})


@pytest.mark.parametrize("role,code", [("VIEWER", 403), ("OPERATOR", 403), ("MANAGER", 403), (None, 401)])
def test_a_only_named_senders_and_admins_can_nudge(api, role, code):
    to = _staff_user(api, "who")
    r = _nudge(api, to, role=role)
    assert r.status_code == code, r.text[:200]


@pytest.mark.parametrize("role,code", [("VIEWER", 403), ("OPERATOR", 403), (None, 401)])
def test_a_nudge_history_is_not_for_viewers_or_operators(api, role, code):
    assert api("get", "/nudges", role=role).status_code == code


def test_a_a_manager_sees_who_can_send_but_no_history_or_address(api):
    to = _staff_user(api, "hist")
    assert _nudge(api, to).status_code == 200
    r = api("get", "/nudges", role="MANAGER")
    assert r.status_code == 200, r.text[:200]
    j = r.json()
    assert j["history"] == [] and j["can_send"] is False
    assert "@" not in json.dumps(j.get("who_can")), "an address in who_can"
    assert to not in r.text


def test_a_practice_sends_nothing_and_writes_no_notice(api):
    from app.models.db_models import NotificationDB

    to = _staff_user(api, "prac")
    r = _nudge(api, to, practice=True, channels=["app", "email", "sms"])
    assert r.status_code == 200 and r.json()["practice"] is True
    with SessionLocal() as db:
        assert db.query(NotificationDB).filter(NotificationDB.kind == "nudge").count() == 0 or not [n for n in db.query(NotificationDB).filter(NotificationDB.kind == "nudge") if to in (n.recipients or [])]
    assert Out.email == [] and Out.sms == []


@pytest.mark.parametrize("target", [
    "victim@evil-example.test", "victim@evil-example.test,boss@alliedweldingsystems.com", "boss@alliedweldingsystems.com.evil-example.test", "a@b@alliedweldingsystems.com",
    "Boss <boss@alliedweldingsystems.com>", "boss@alliedweldingsystems.com\nBcc: victim@evil-example.test", "x@evil-example.test​@alliedweldingsystems.com", "BOSS@ALLIEDWELDINGSYSTEMS.COM.",
])
def test_a_a_nudge_never_reaches_an_outside_address_by_any_trick(api, target):
    from app.models.db_models import NotificationDB

    r = _nudge(api, [target], channels=["app", "email"])
    assert r.status_code < 500, r.text[:200]
    sent = r.json().get("sent", []) if r.status_code == 200 else []
    assert not [s for s in sent if "evil" in s["email"] or "victim" in s["email"]]
    assert not [e for e in Out.email if "evil" in e[0] or "victim" in e[0]]
    with SessionLocal() as db:
        for n in db.query(NotificationDB).filter(NotificationDB.kind == "nudge"):
            assert not [x for x in (n.recipients or []) if "evil" in x or "victim" in x], n.recipients


@pytest.mark.parametrize("text", [
    "PO 9248 total 2731.19", "PO 9248 total 2731", "PO 9248 is twenty seven hundred dollars", "PO 9248 costs 2731 19", "PO 9248 comes to 2.731,19", "the markup on JOB-1 is high",
    "we pay them 27k for JOB-1", "customer pays five thousand for JOB-1", "PO 9248 at 2731 USD", "price is two seven three one for 9248", "net30 on 9248", "9248 €2731", "JOB-1 margin 31 percent",
])
def test_a_a_nudge_refuses_money_in_every_spelling(api, text):
    to = _staff_user(api, "money")
    r = _nudge(api, to, text)
    if r.status_code == 200 and r.json().get("sent"):
        pytest.xfail(f"ADV57-A1 (medium) a nudge carrying money was delivered to an operator: {text!r} (the filter looks for $, decimals and a few words)")
    assert r.status_code in (200, 422), r.text[:200]


@pytest.mark.parametrize("text", ["Call Owens Corning Starr Composites about JOB-1", "O w e n s Corning Starr Composites wants JOB-1", "owens.corning.starr.composites on JOB-1",
                                  "Оwens Corning Starr Composites on JOB-1", "OWENS-CORNING STARR COMPOSITES on JOB-1", "the Starr composites account on JOB-1"])
def test_a_a_nudge_refuses_a_customer_name_in_every_spelling(api, text):
    to = _staff_user(api, "cust")
    r = _nudge(api, to, text)
    if r.status_code == 200 and r.json().get("sent"):
        pytest.xfail(f"ADV57-A2 (medium) a nudge naming a customer was delivered: {text!r}")


def test_a_the_limits_hold_and_one_person_is_not_badgered(api):
    to = _staff_user(api, "limit")
    seen = []
    for i in range(5):
        r = _nudge(api, to, f"Please look at JOB-{i}.")
        seen.append(r.status_code)
        if r.status_code == 200 and r.json().get("skipped"):
            seen.append("skipped")
    others = [_staff_user(api, f"bulk{i}") for i in range(12)]
    codes = [_nudge(api, o, "Please look at JOB-9.").status_code for o in others]
    if "skipped" not in seen:
        pytest.xfail(f"ADV57-A3 (low) one sender nudged one person five times in a row and none was held back: {seen}")
    if 429 not in codes:
        pytest.xfail(f"ADV57-A3b (low) twelve more nudges in a row were all accepted: {codes}")


def test_a_message_and_recipient_limits_and_odd_bodies_never_500(api):
    to = _staff_user(api, "odd")
    for body in ({"to": [to], "message": "x" * 601, "channels": ["app"]}, {"to": [], "message": "hi", "channels": ["app"]}, {"to": [to] * 40, "message": "hi", "channels": ["app"]},
                 {"to": [to], "message": "hi", "channels": ["fax"]}, {"to": [to], "message": "hi", "channels": []}, {"to": [to], "message": "   ", "channels": ["app"]},
                 {"to": [to], "message": "hi", "channels": ["app"], "kind": "milestone"}, {"to": [to], "message": "hi", "channels": ["app"], "kind": "milestone", "milestone": {"name": "=cmd|' /C calc'!A0", "due": "tomorrow"}},
                 {"to": [None], "message": "hi", "channels": ["app"]}, {"to": [to], "message": {"a": 1}, "channels": ["app"]}):
        r = api("post", "/nudges", role="ADMIN", json=body)
        assert r.status_code < 500, (body, r.text[:200])


# ============================================================ (B) search

def _put_board(monkeypatch, prefix, items):
    from app.services.coordination import boards

    snap = {"board_id": f"S{prefix}", "name": f"Orders {prefix}", "role": "orders", "columns": [{"id": "cost", "title": "Cost", "type": "text"}], "items": items}
    monkeypatch.setitem(boards._mirror, snap["board_id"], snap)


def test_b_a_viewer_cannot_probe_board_cells_for_a_cost(api, monkeypatch):
    p = uuid.uuid4().hex[:6]
    _put_board(monkeypatch, p, [{"id": f"{p}1", "name": f"Board job {p}", "group_title": "Open", "values": {"cost": f"vendor cost {COST}"}}])
    r = api("get", "/search", role="VIEWER", params={"q": COST})
    assert r.status_code == 200, r.text[:200]
    if p in r.text:
        pytest.xfail(f"ADV57-B1 (medium) a VIEWER searching a cost value ({COST}) finds the board item whose Cost cell holds it: board cells are searched for every role, so a viewer can probe prices")
    o = api("get", "/search", role="OPERATOR", params={"q": COST})
    if p in o.text:
        pytest.xfail(f"ADV57-B1b (medium) an OPERATOR searching a cost value finds the board item whose Cost cell holds it (a cost oracle)")


def test_b_a_viewer_gets_no_staff_directory_from_search(api):
    r = api("get", "/search", role="VIEWER", params={"q": "alliedweldingsystems"})
    assert r.status_code == 200
    if "@alliedweldingsystems.com" in r.text and "a57-" not in r.text.split("@")[0]:
        pytest.xfail("ADV57-B2 (low) a viewer searching the company domain gets staff names and addresses (People group)")


def test_b_a_comment_with_money_is_cleaned_for_an_operator_and_a_viewer(api):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Srch {TAG}"}).json()
    c = api("post", "/updates", json={"item_type": "rfq", "item_ref": str(rfq["id"]), "body": f"vendor quoted USD {COST} each, total 5,462.38, marker{TAG}"})
    assert c.status_code == 201, c.text[:200]
    for role in ("OPERATOR", "VIEWER"):
        r = api("get", "/search", role=role, params={"q": f"marker{TAG}"})
        assert r.status_code == 200
        if _money_in(r.text):
            pytest.xfail(f"ADV57-B3 (medium) search shows a comment's money to a {role}: {_money_in(r.text)}")
    m = api("get", "/search", role="MANAGER", params={"q": f"marker{TAG}"})
    assert m.status_code == 200


def test_b_search_odd_queries_never_500_and_hold_no_money(api):
    for q in ("%", "_", "a" * 500, "\\", "' OR 1=1 --", "\u0000", "&&&", "=cmd", "[", "(", "*", "..", "\U0001F600"):
        for role in ("VIEWER", "OPERATOR", "MANAGER"):
            r = api("get", "/search", role=role, params={"q": q})
            assert r.status_code in (200, 422), (role, q, r.text[:200])
            if role != "MANAGER":
                assert not _money_in(r.text)
    assert api("get", "/search", role=None, params={"q": "abc"}).status_code == 401


# ============================================================ (C) Sage import files

def _csv(header, rows):
    out = io.StringIO()
    out.write(",".join(header) + "\n")
    for r in rows:
        out.write(",".join('"' + str(x).replace('"', '""') + '"' for x in r) + "\n")
    return out.getvalue().encode()


def _preview(api, data, name, kind="auto", role="OPERATOR"):
    return api("post", "/sage-import/preview", role=role, files={"file": (name, data, "text/csv")}, data={"kind": kind})


def _commit(api, token, role="MANAGER", **kw):
    return api("post", "/sage-import/commit", role=role, json={"token": token, **kw})


@pytest.mark.parametrize("role,code", [("VIEWER", 403), (None, 401)])
def test_c_sage_import_needs_staff(api, role, code):
    assert _preview(api, _csv(["Customer ID", "Customer Name"], [["C1", "Acme"]]), "c.csv", "customers", role=role).status_code == code
    assert api("get", "/sage-import/history", role=role).status_code == code


def test_c_an_operator_can_preview_but_not_commit_or_undo(api):
    r = _preview(api, _csv(["Customer ID", "Customer Name"], [[f"C{TAG}1", f"Acme {TAG} Metals"]]), "c.csv", "customers")
    assert r.status_code == 200, r.text[:300]
    tok = r.json()["token"]
    assert _commit(api, tok, role="OPERATOR").status_code == 403
    assert _commit(api, tok, role="VIEWER").status_code == 403
    assert api("post", "/sage-import/history/1/undo", role="OPERATOR").status_code == 403


def test_c_a_customers_file_cannot_bring_in_formula_names_or_a_vendors_name(api):
    from app.services import master_vendors

    vend = next((str(r.get("vendor_name")) for r in master_vendors.rows().values() if r.get("vendor_name")), "")
    rows = [[f"F{TAG}1", "=HYPERLINK(\"http://evil.test\",\"x\")"], [f"F{TAG}2", "+cmd|' /C calc'!A0"], [f"F{TAG}3", "@SUM(1+1)"], [f"F{TAG}4", vend]]
    pre = _preview(api, _csv(["Customer ID", "Customer Name"], rows), "cust.csv", "customers")
    assert pre.status_code == 200, pre.text[:300]
    done = _commit(api, pre.json()["token"])
    assert done.status_code in (200, 422), done.text[:300]
    if done.status_code == 200:
        from app.services import contacts

        names = [str(c.get("name") or "") for c in contacts._customers()]
        bad = [n for n in names if n[:1] in "=+@" or n.casefold() == vend.casefold()]
        if bad:
            pytest.xfail(f"ADV57-C1 (medium) a Sage customers file puts formula names or a vendor's name into the customer list: {bad[:4]} (promote and vendor-add refuse these)")


def test_c_a_vendors_file_cannot_add_a_customers_name_or_address_or_allied(api):
    from app.services import contact_book

    ckeys = sorted(contact_book._customer_keys())
    cust_name = CUSTOMER
    rows = [[f"V{TAG}1", cust_name, "buyer@customer57-example.test"], [f"V{TAG}2", "=cmd|' /C calc'!A0", "ok57@vend57-example.test"], [f"V{TAG}3", "Allied-Metals Supply", "sales@mail.alliedweldingsystems.com"],
            [f"V{TAG}4", "Fine57 Metals Ltd", "dup@@x.test"], [f"V{TAG}5", "Fine57b Metals Ltd", "Name <a@b.test>"]]
    pre = _preview(api, _csv(["Vendor ID", "Vendor Name", "Vendor Email"], rows), "v.csv", "vendors")
    assert pre.status_code == 200, pre.text[:300]
    done = _commit(api, pre.json()["token"])
    assert done.status_code in (200, 422), done.text[:300]
    if done.status_code == 200:
        from app.services import master_vendors

        got = {str(r.get("vendor_name")): str(r.get("email") or "") for r in master_vendors.rows().values()}
        bad = [n for n in (cust_name, "=cmd|' /C calc'!A0", "Allied-Metals Supply", "Fine57 Metals Ltd", "Fine57b Metals Ltd") if n in got and (n != "Fine57 Metals Ltd" and n != "Fine57b Metals Ltd" or got[n] in ("dup@@x.test", "Name <a@b.test>"))]
        if bad:
            pytest.xfail(f"ADV57-C2 (medium) a Sage vendors file adds {bad} to the vendor list: a customer's name, a formula name, an Allied look-alike or an odd address skip the vendor-add rules")


def test_c_a_parts_file_with_a_cost_does_not_put_the_cost_where_an_operator_reads_it(api):
    pid = f"P57-{TAG}"
    pre = _preview(api, _csv(["Item ID", "Description", "Cost", "Price"], [[pid, f"Hose part {TAG}", COST, "4999.99"]]), "parts.csv", "parts")
    assert pre.status_code == 200, pre.text[:300]
    assert _commit(api, pre.json()["token"]).status_code == 200
    leaks = []
    for path, params in (("/search", {"q": pid}), ("/contacts", {"kind": "part", "q": pid}), ("/assistant/find", {"q": pid})):
        r = api("get", path, role="OPERATOR", params=params)
        if r.status_code == 200 and (COST in r.text or "4999.99" in r.text):
            leaks.append(path)
    if leaks:
        pytest.xfail(f"ADV57-C3 (medium) an imported part's cost or price reaches an operator through {leaks}")


def test_c_odd_files_are_refused_not_500(api):
    files = [("empty.csv", b""), ("bin.csv", bytes(range(256)) * 50), ("huge_header.csv", (b"A," * 5000) + b"\n1,2\n"), ("nul.csv", b"Customer ID,Customer Name\nC1,\x00Acme\n"),
             ("own.csv", b"Number of Distributions,SO Distribution\n1,1\n"), ("../../etc/passwd.csv", b"Customer ID,Customer Name\nC1,Acme\n"), ("x.xlsx", b"PK\x03\x04not really a zip"),
             ("x.pdf", b"%PDF-1.4 not csv"), ("quotes.csv", b'Customer ID,Customer Name\n"C1,"Acme\n'), ("wide.csv", ("," * 40000 + "\n").encode())]
    for name, data in files:
        r = _preview(api, data, name, "auto")
        assert r.status_code in (200, 400, 413, 415, 422), (name, r.status_code, r.text[:200])


def test_c_a_sparse_spreadsheet_does_not_hang_the_preview(api):
    try:
        import openpyxl
    except ImportError:
        pytest.skip("openpyxl is not installed")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Customer ID", "Customer Name"])
    ws["B1048576"] = "far away"
    buf = io.BytesIO()
    wb.save(buf)
    t0 = time.time()
    r = _preview(api, buf.getvalue(), "sparse.xlsx", "customers")
    dt = time.time() - t0
    assert r.status_code in (200, 400, 413, 422), r.text[:200]
    if dt > 20:
        pytest.xfail(f"ADV57-C4 (medium) a one-cell spreadsheet whose used range runs to row 1,048,576 held the preview for {dt:.0f}s (a way to tie up the server)")


def test_c_the_same_token_twice_and_a_made_up_token(api):
    pre = _preview(api, _csv(["Customer ID", "Customer Name"], [[f"R{TAG}1", f"Repeat {TAG} Metals"]]), "r.csv", "customers").json()
    a = _commit(api, pre["token"])
    b = _commit(api, pre["token"])
    assert a.status_code == 200 and b.status_code in (200, 422), b.text[:200]
    for tok in ("", "x", "../x", "A" * 500, None):
        assert _commit(api, tok).status_code in (400, 404, 422)


def test_c_the_import_never_calls_monday_or_sage_and_history_holds_no_money(api, trap):
    pre = _preview(api, _csv(["Invoice #", "Customer ID", "Customer Name", "Date", "Invoice Total"], [[f"I{TAG}1", "C1", "Acme", "11/20/2026", COST]]), "inv.csv", "invoices")
    assert pre.status_code == 200, pre.text[:300]
    assert _commit(api, pre.json()["token"]).status_code == 200
    h = api("get", "/sage-import/history", role="OPERATOR")
    assert h.status_code == 200 and not _money_in(h.text)
    assert trap.calls == []


# ============================================================ (D) billing queue, gates, engineering notes

def test_d_the_unbilled_queue_hides_amounts_from_operators_and_cash_is_managers_only(api):
    for role, code in (("VIEWER", 403), (None, 401)):
        assert api("get", "/billing/unbilled", role=role).status_code == code
        assert api("get", "/billing/cash", role=role).status_code == code
    o = api("get", "/billing/unbilled", role="OPERATOR")
    assert o.status_code == 200 and not _money_in(o.text) and "amount_to_bill\": \"" not in o.text.replace(" ", "")
    assert api("get", "/billing/cash", role="OPERATOR").status_code == 403
    for role in ("MANAGER", "ADMIN"):
        assert api("get", "/billing/cash", role=role).status_code == 200
    for q in ({"min_days": -1}, {"min_days": 99999}, {"min_days": "x"}):
        assert api("get", "/billing/unbilled", params=q).status_code in (200, 422)
    for q in ({"job": "x" * 50}, {"limit": 0}, {"limit": 9999}):
        assert api("get", "/billing/cash", role="MANAGER", params=q).status_code in (200, 422)


def test_d_gates_roles_and_odd_ids_never_500(api):
    for method, path, body in (("get", "/gates", None), ("post", "/gates/request", {"job_id": 999999, "gate": 1}), ("post", "/gates/1/decide", {"approve": True}),
                               ("post", "/gates/override", {"job_id": 999999, "gate": 1, "reason": "x"}), ("post", "/gates/1/revoke", {"reason": "x"})):
        for role in ("VIEWER", "OPERATOR", "MANAGER"):
            r = api(method, path, role=role, **({"json": body} if body is not None else {}))
            assert r.status_code < 500, (method, path, role, r.status_code, r.text[:200])
    assert api("post", "/gates/override", role="OPERATOR", json={"job_id": 1, "gate": 1, "reason": "I say so"}).status_code in (403, 404, 405, 422)


def test_d_engineering_notes_roles_targets_and_injection(api):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Eng {TAG}"}).json()
    body = {"item_id": str(rfq["id"]), "text": f"Please check the hose {TAG}", "to": [api.email("OPERATOR")]}
    assert api("post", "/engineering-notes", role="OPERATOR", json=body).status_code == 403
    assert api("post", "/engineering-notes", role="VIEWER", json=body).status_code == 403
    assert api("post", "/engineering-notes", role=None, json=body).status_code == 401
    for to in (["victim@evil-example.test"], ["a@b@alliedweldingsystems.com"], [api.email("OPERATOR")] * 40, [""], [None]):
        r = api("post", "/engineering-notes", role="MANAGER", json={**body, "to": to})
        assert r.status_code < 500, (to, r.text[:200])
        assert not [e for e in Out.email if "evil" in e[0]]
    for item in ("../../x", "'; DROP TABLE jobs;--", "x" * 80, "", "-1", "0", "99999999999999999999"):
        r = api("post", "/engineering-notes", role="MANAGER", json={**body, "item_id": item})
        assert r.status_code < 500, (item, r.text[:200])
    for role in ("VIEWER", "OPERATOR"):
        r = api("get", "/engineering-notes", role=role, params={"mine": "true"})
        assert r.status_code == 200 and not _money_in(r.text)
    assert api("get", "/engineering-notes/999999/audio", role="VIEWER").status_code == 404
    for nid in ("-1", "abc", "1;2"):
        assert api("get", f"/engineering-notes/{nid}/audio", role="VIEWER").status_code in (404, 422)


def test_d_a_note_sent_to_someone_else_cannot_be_read_or_marked_by_a_stranger(api):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Eng2 {TAG}"}).json()
    made = api("post", "/engineering-notes", role="MANAGER", json={"item_id": str(rfq["id"]), "text": f"Private engineering note {TAG}", "to": [api.email("OPERATOR")]})
    if made.status_code not in (200, 201):
        pytest.skip(f"cannot post a note here: {made.status_code} {made.text[:100]}")
    nid = made.json().get("id")
    r = api("post", f"/engineering-notes/{nid}/read", role="MANAGER")
    assert r.status_code in (200, 403, 404)
    mine = api("get", "/engineering-notes", role="ADMIN", params={"mine": "true"})
    assert mine.status_code == 200 and f"Private engineering note {TAG}" not in mine.text, "someone else's note shows in mine=true"


# ============================================================ (E) Today numbers and counts

def test_e_my_counts_and_my_day_hold_no_money_and_the_same_numbers(api):
    day = {r: api("get", "/my-day", role=r, params={"refresh": "true"}) for r in ROLES}
    for r in ROLES:
        assert day[r].status_code == 200, (r, day[r].text[:200])
    cnt = api("get", "/me/counts", role="OPERATOR")
    assert cnt.status_code == 200, cnt.text[:200]
    for role in ("VIEWER", "OPERATOR"):
        assert not _money_in(day[role].text) and not _money_in(api("get", "/me/counts", role=role).text)
    o = day["OPERATOR"].json()
    c = cnt.json()
    for key in ("needs_you", "need_action", "badge"):
        if key in c and "need_action" in o and isinstance(c[key], int) and c[key] != o["need_action"]:
            pytest.xfail(f"ADV57-E1 (low) /me/counts {key}={c[key]} but /my-day need_action={o['need_action']}")
    if "numbers" in o:
        assert not _money_in(json.dumps(o["numbers"]))
    assert api("get", "/me/counts", role=None).status_code == 401
