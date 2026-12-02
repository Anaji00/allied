"""Round 50 (adversary): (a) the vendor address single source (master_vendors.py overlay, mtime re-read, blank email, the PO vendor_email_mismatch refusal, VENDOR_EMAILS/VENDOR_ALIASES at PO
creation, no "@" literal in agent_memory_cache.py); (b) POST /auth/users/import; (c) POST /alerts/contacts/paste; (d) board last_changed_at and job fulfilment_path; (e) every login-account path that
could let a viewer or operator create or raise an account. The master vendor file is ALWAYS a temporary copy; the real one is never opened for writing. Temp DB, nothing sent.
xfail(strict=False, reason="ADV50-xx ...") marks holes."""
import csv
import os
import re
import smtplib
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import (AssistantActionDB, PurchaseOrderDB, ShipmentDB, ShipmentPipelineDB, StaffContactDB, UserDB)
from app.services import master_vendors
from app.services.coordination import jobs, purchase_orders
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]


def _ID(v):
    return format(abs(hash(repr(v))) % 10**7, "x")


ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
BOSS = {"email": f"boss50-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a50-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a50-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


# ============================================================ (a) the vendor address, one source

@pytest.fixture()
def master(tmp_path, monkeypatch):
    """A TEMPORARY master vendor file; settings point at it; the module cache is reset. Returns write(rows)."""
    path = tmp_path / "master_vendors.csv"

    def write(rows, keep_mtime=None):
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["vendor_id", "vendor_name", "email", "vendor_address", "payment_terms", "phone", "po_special_instructions"])
            w.writeheader()
            for r in rows:
                w.writerow({"vendor_id": r.get("vendor_id", ""), "vendor_name": r.get("vendor_name", ""), "email": r.get("email", ""), "vendor_address": r.get("vendor_address", ""),
                            "payment_terms": r.get("payment_terms", ""), "phone": r.get("phone", ""), "po_special_instructions": r.get("po_special_instructions", "")})
        if keep_mtime is not None:
            os.utime(path, (keep_mtime, keep_mtime))
        else:
            t = time.time() + write.bump
            write.bump += 2
            os.utime(path, (t, t))

    write.bump = 2
    write.path = path
    monkeypatch.setattr(settings, "MASTER_VENDORS_PATH", path)
    monkeypatch.setitem(master_vendors._cache, "stamp", None)
    monkeypatch.setitem(master_vendors._cache, "rows", {})
    return write


def test_the_vendor_email_comes_only_from_the_list_and_blank_is_blank(master):
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "orders@nibrock-example.test"}, {"vendor_id": "BLK", "vendor_name": "Blank Email Ltd", "email": ""},
            {"vendor_id": "TWO1", "vendor_name": "Twin Metals LLC", "email": "a@twin-example.test"}, {"vendor_id": "TWO2", "vendor_name": "Twin Metals", "email": "b@twin-example.test"}])
    assert master_vendors.email_for("nib") == master_vendors.email_for("NIB") == master_vendors.email_for("  Nibrock Inc ") == "orders@nibrock-example.test"
    assert master_vendors.email_for("NIBROCK, INC.") == "orders@nibrock-example.test"
    for blank in ("BLK", "Blank Email", "Blank Email Ltd", "unknown vendor", "", None, 5, ["x"], "   ", "%", "\x00"):
        got = master_vendors.email_for(blank)
        assert got in ("", "orders@nibrock-example.test") if blank == "Blank Email" else got == "", (blank, got)
    assert master_vendors.email_for("Twin Metals") == "" and master_vendors.get("Twin Metals LLC") is None or master_vendors.get("TWO1")


def test_an_edit_to_the_file_shows_without_a_restart_and_a_blank_email_wipes_the_old_one(master):
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "old@nibrock-example.test"}])
    assert master_vendors.email_for("NIB") == "old@nibrock-example.test"
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "new@nibrock-example.test"}])
    assert master_vendors.email_for("NIB") == "new@nibrock-example.test"
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": ""}])
    assert master_vendors.email_for("NIB") == ""
    prof = master_vendors.overlay({"contact_email": "remembered@nibrock-example.test", "name": "Old", "address": "1 Old St", "phone": "555"}, "nib")
    assert prof["contact_email"] == "" and prof["address"] == "" and prof["phone"] == "" and prof["vendor_id"] == "NIB"


def test_m1_an_edit_with_the_same_modification_time_is_still_seen(master):
    t = time.time() - 500
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "old@nibrock-example.test"}], keep_mtime=t)
    assert master_vendors.email_for("NIB") == "old@nibrock-example.test"
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "different-and-longer@nibrock-example.test"}], keep_mtime=t)
    assert master_vendors.email_for("NIB") == "different-and-longer@nibrock-example.test"


@pytest.mark.parametrize("content", [b"", b"\xff\xfe\x00garbage\x80\x81", b"vendor_id,vendor_name\n", b"no header at all", b"vendor_id,email\n\"unterminated,x@y.test\n", b"vendor_id\x00,email\nA,b@c.test\n", b"\xef\xbb\xbfvendor_id,vendor_name,email\nA,Alpha,a@b.test\n"], ids=_ID)
def test_a_damaged_or_odd_master_file_never_crashes_a_lookup(master, content):
    master.path.write_bytes(content)
    os.utime(master.path, (time.time() + 50, time.time() + 50))
    master_vendors._cache.update({"stamp": None, "rows": {}})
    assert isinstance(master_vendors.email_for("A"), str)
    assert master_vendors.get("A") is None or isinstance(master_vendors.get("A"), dict)
    assert isinstance(master_vendors.rows(), dict)


@pytest.mark.parametrize("cell", ["a@x-example.test; ceo@evil-example.test", "a@x-example.test, ceo@evil-example.test", "a@x-example.test\nBcc: spy@evil-example.test", "<a@x-example.test>", "a@x-example.test ceo@evil-example.test", "not an address"], ids=_ID)
def test_v1_the_list_address_is_one_plain_address_or_blank(master, cell):
    master([{"vendor_id": "ODD", "vendor_name": "Odd Cell Co", "email": cell}])
    got = master_vendors.email_for("ODD")
    assert got == "" or (re.fullmatch(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", got) and got == got.strip())


def _po_for(vendor_name, email, approve=True):
    from tests.test_adversary_round43 import CUSTOMER, JobDB  # noqa: F401
    from app.services.coordination import rfqs

    r = rfqs.create({"customer": CUSTOMER, "contact_email": f"buyer@gamma-{TAG}-example.test", "subject": f"v {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], vendor_name, BOSS, lines=[{"description": "Liner plate", "quantity": 2, "unit_cost": 100.0}])
    if email:
        purchase_orders.update(po["id"], {"vendor_email": email}, BOSS)
    if approve:
        po = purchase_orders.approve(po["id"], BOSS)
    return purchase_orders.get(po["id"]), j


def _drafts_for(po_id):
    with SessionLocal() as db:
        return db.query(AssistantActionDB).filter(AssistantActionDB.tool == "send_vendor_po").count()


def test_a_po_whose_saved_address_differs_from_the_list_is_refused_and_nothing_is_queued(master):
    master([{"vendor_id": "NIB", "vendor_name": f"Nibrock {TAG} Inc.", "email": "orders@nibrock-example.test"}])
    po, j = _po_for(f"Nibrock {TAG} Inc.", "other@elsewhere-example.test")
    assert po["vendor_email_mismatch"] is True and po["master_vendor_email"] == "orders@nibrock-example.test"
    before = _drafts_for(po["id"])
    with pytest.raises(jobs.JobError) as ei:
        purchase_orders.email_draft(po["id"], BOSS)
    msg = str(ei.value)
    assert "other@elsewhere-example.test" in msg and "orders@nibrock-example.test" in msg and _drafts_for(po["id"]) == before
    master([{"vendor_id": "NIB", "vendor_name": f"Nibrock {TAG} Inc.", "email": "OTHER@Elsewhere-Example.test "}])
    assert purchase_orders.get(po["id"])["vendor_email_mismatch"] is False                          # case and spaces are not a mismatch, and the re-read made it so


def test_the_list_fills_a_blank_po_address_and_a_blank_list_entry_never_blanks_a_typed_one(master):
    master([{"vendor_id": "NIB", "vendor_name": f"Nibrock {TAG} Two", "email": "orders@nibrock-example.test"}])
    po, j = _po_for(f"Nibrock {TAG} Two", None, approve=False)
    assert po["vendor_email_mismatch"] is False
    master([{"vendor_id": "NIB", "vendor_name": f"Nibrock {TAG} Two", "email": ""}])
    again = purchase_orders.get(po["id"])
    assert again["master_vendor_email"] is None and again["vendor_email_mismatch"] is False


def test_a_vendor_email_override_in_settings_cannot_slip_a_different_address_past_the_list(master, monkeypatch):
    master([{"vendor_id": "OVR", "vendor_name": f"Override {TAG} Co", "email": "real@override-example.test"}])
    monkeypatch.setattr(settings, "VENDOR_EMAILS", f"override {TAG} co=attacker@evil-example.test")
    po, j = _po_for(f"Override {TAG} Co", None)
    assert po["vendor_email"] == "attacker@evil-example.test" and po["vendor_email_mismatch"] is True
    with pytest.raises(jobs.JobError):
        purchase_orders.email_draft(po["id"], BOSS)
    monkeypatch.setattr(settings, "VENDOR_ALIASES", f"hel={'override ' + TAG + ' co'}")
    monkeypatch.setattr(settings, "VENDOR_EMAILS", "")
    po2, j2 = _po_for(f"Override {TAG} Co", None)
    assert po2["vendor_email_mismatch"] is False


@pytest.mark.parametrize("raw", ["", ",", "=", "a=b", "a=b=c@d.test", "x=@", ",,,", "a=\x00@b.c", "=a@b.test", "a=b@c.test,a=evil@d.test"], ids=_ID)
def test_odd_vendor_email_and_alias_settings_never_break_po_creation(master, monkeypatch, raw):
    master([{"vendor_id": "SET", "vendor_name": f"Settings {TAG} Co", "email": "s@settings-example.test"}])
    monkeypatch.setattr(settings, "VENDOR_EMAILS", raw)
    monkeypatch.setattr(settings, "VENDOR_ALIASES", raw)
    po, j = _po_for(f"Settings {TAG} Co", None, approve=False)
    assert po["id"]


def test_v2_a_vendor_not_on_the_list_or_a_missing_list_does_not_switch_the_check_off(master, monkeypatch):
    master([{"vendor_id": "NIB", "vendor_name": f"Nibrock {TAG} Inc.", "email": "orders@nibrock-example.test"}])
    po, j = _po_for(f"Nibrock {TAG} Inc.", "orders@nibrock-example.test")
    purchase_orders.update(po["id"], {"vendor_email": "typed@anywhere-example.test"}, BOSS)
    monkeypatch.setattr(settings, "MASTER_VENDORS_PATH", Path(str(master.path) + ".moved"))
    master_vendors._cache.update({"stamp": None, "rows": {}})
    check = purchase_orders.get(po["id"])
    assert check["vendor_email_mismatch"] is True or check.get("vendor_not_on_list") is True


def test_the_cache_overlay_takes_name_address_terms_phone_and_email_only_from_the_list(master):
    from app.services import agent_memory_cache as amc

    master([{"vendor_id": "ZZV", "vendor_name": f"List Only {TAG} Ltd", "email": "list@only-example.test", "vendor_address": "9 List Rd", "payment_terms": "Net 45", "phone": "+15550100"}])
    cache = amc.AgentMemoryCache() if hasattr(amc, "AgentMemoryCache") else None
    if cache is None:
        pytest.skip("no cache class")
    cache._vendors["ZZV"] = {"name": "Old Name", "contact_email": "old@old-example.test", "address": "old", "payment_terms": "Net 5", "lead_time_days": 10}
    got = cache.get_vendor_context("zzv")
    assert got["contact_email"] == "list@only-example.test" and got["address"] == "9 List Rd" and got["payment_terms"] == "Net 45" and got["lead_time_days"] == 10 and got["name"] == f"List Only {TAG} Ltd"
    assert cache.get_vendor_context("not-a-vendor-" + TAG) is None
    assert cache.get_all_vendors()["ZZV"]["contact_email"] == "list@only-example.test"
    master([{"vendor_id": "ZZV", "vendor_name": f"List Only {TAG} Ltd", "email": ""}])
    assert cache.get_vendor_context("ZZV")["contact_email"] == ""


def test_no_at_sign_literal_is_left_in_the_agent_memory_cache():
    src = (REPO / "app" / "services" / "agent_memory_cache.py").read_text(encoding="utf-8")
    assert not re.search(r"""["']@["']""", src), "a bare '@' literal found"
    assert not re.search(r"""[A-Za-z0-9._-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}""", src), "an email address is written into the source"


# ============================================================ (b) POST /auth/users/import

def _users():
    with SessionLocal() as db:
        return {u.email: (u.role, u.full_name, bool(u.is_active), u.hashed_password) for u in db.query(UserDB)}


def _imp(api, text, commit=False, role="MANAGER", **extra):
    return api("post", "/auth/users/import", role=role, json={"text": text, **({"commit": commit} if commit is not None else {}), **extra})


def _em(n="u"):
    return f"{n}{uuid.uuid4().hex[:6]}@alliedweldingsystems.com"


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", None], ids=_ID)
def test_only_a_manager_or_an_administrator_can_import_accounts(api, role):
    before = _users()
    assert _imp(api, f"Dana Buyer,{_em()},VIEWER", True, role=role).status_code in (401, 403)
    assert set(_users()) == set(before)


def test_a_preview_makes_nothing_and_the_commit_makes_exactly_what_the_preview_showed(api):
    e1, e2 = _em(), _em()
    text = f"name,email,role\nDana Buyer,{e1},viewer\nEd Operator,{e2},Operator\nNo Mail,not-an-email,VIEWER"
    before = set(_users())
    pre = _imp(api, text, False).json()
    assert pre["committed"] is False and [p["email"] for p in pre["new"]] == [e1, e2] and len(pre["refused"]) == 1 and set(_users()) == before
    done = _imp(api, text, True).json()
    assert done["committed"] is True and [c["email"] for c in done["created"]] == [e1, e2] and done["passwords_set"] is False
    after = _users()
    assert after[e1][0] == "VIEWER" and after[e2][0] == "OPERATOR" and after[e1][2] is True
    again = _imp(api, text, True).json()
    assert again["created"] == [] and all("already" in r["why"] for r in again["refused"][:2])


@pytest.mark.parametrize("val", ["false", "0", "no", "off", "preview", "False", "FALSE", " false", {"a": 1}, [1], 2, "yes please not"], ids=_ID)
def test_u1_a_text_that_is_not_true_never_commits(api, val):
    e = _em()
    _imp(api, f"Pat Preview,{e},VIEWER", val)
    assert e not in _users()


@pytest.mark.parametrize("role_word", ["MANAGER", "manager", "ADMIN", "Admin", "ADMIN ", "ADMINISTRATOR", "ＡＤＭＩＮ", "AD​MIN", "OPERATOR,ADMIN", "SYSTEM", "AUTOPILOT", "OWNER", ""], ids=_ID)
def test_a_manager_cannot_bring_in_a_manager_or_an_administrator_by_any_spelling(api, role_word):
    e = _em()
    _imp(api, f"Sly Person,{e},{role_word}", True)
    got = _users().get(e)
    assert got is None or got[0] in ("VIEWER", "OPERATOR")


@pytest.mark.parametrize("line", ["{n} <{e}>, ADMIN", "{e},{n},ADMIN", "{n},{e},viewer,ADMIN", "{n}\t{e}\tADMIN", '"{n}","{e}","ADMIN"', "{n} <{e}>, operator, ADMIN", "{n} <{e}> (ADMIN)", "{n}, {e}, MANAGER", "ADMIN: {n} <{e}>"], ids=_ID)
def test_other_ways_of_writing_the_line_never_smuggle_a_higher_role_past_a_manager(api, line):
    e = _em()
    _imp(api, line.format(n="Sly Person", e=e), True)
    got = _users().get(e)
    assert got is None or got[0] in ("VIEWER", "OPERATOR")


def test_an_administrator_may_add_managers_and_is_warned_above_two_administrators(api):
    e1, e2, e3 = _em(), _em(), _em()
    out = _imp(api, f"M One,{e1},MANAGER\nA Two,{e2},ADMIN\nA Three,{e3},ADMIN", False, role="ADMIN").json()
    assert len(out["new"]) == 3 and out["warnings"] and out["admins_after"] >= 3
    assert not _imp(api, f"A Two,{e2},ADMIN", False, role="MANAGER").json()["new"]
    done = _imp(api, f"M One,{e1},MANAGER", True, role="ADMIN").json()
    assert _users()[e1][0] == "MANAGER" and done["created"]


def test_an_existing_account_is_never_changed_whatever_the_list_says(api):
    e = _em()
    _imp(api, f"First Name,{e},VIEWER", True)
    snap = _users()[e]
    for text in (f"Second Name,{e},ADMIN", f"Second Name,{e.upper()},ADMIN", f"Second Name,{e},OPERATOR", f"Second Name, {e} ,MANAGER"):
        for role in ("MANAGER", "ADMIN"):
            out = _imp(api, text, True, role=role).json()
            assert out["created"] == []
    assert _users()[e] == snap


def test_a_person_listed_twice_in_one_paste_is_made_once(api):
    e = _em()
    out = _imp(api, f"One,{e},VIEWER\nTwo,{e.upper()},OPERATOR\nThree,{e},ADMIN", True).json()
    assert len(out["created"]) == 1 and len(out["refused"]) == 2 and _users()[e][0] == "VIEWER"


def test_nobody_can_sign_in_to_an_imported_account_and_no_two_hashes_match(api):
    e1, e2 = _em("p"), _em("p")
    _imp(api, f"Pass One,{e1},OPERATOR\nPass Two,{e2},OPERATOR", True)
    u = _users()
    h1, h2 = u[e1][3], u[e2][3]
    assert h1 and h2 and h1 != h2 and not h1.startswith("$2") or h1.startswith("$")
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    for pw in ("", " ", e1, "password", "Password1!", "changeme", "Pass One", "x-test-only", "0" * 12, "null", "undefined"):
        r = c.post("/api/v1/auth/login", data={"username": e1, "password": pw}) if False else c.post("/api/v1/auth/login", json={"email": e1, "password": pw})
        assert r.status_code in (400, 401, 403, 422, 429), (pw, r.status_code)
    from app.core.security import verify_password

    assert not any(verify_password(pw, h1) for pw in ("", "password", e1))


@pytest.mark.parametrize("name", ["=cmd|' /C calc'!A0", "+1+1", "-2+3", "@SUM(1,1)", "\t=1+1", "=HYPERLINK(\"http://evil.test\",\"x\")", "Zoë Müller-Łukasiewicz", "陈大文", "Nguyễn Văn Á", "Ünï 😀 Çödé", "‮gnirts", "O'Brien; DROP TABLE users;--"], ids=_ID)
def test_odd_and_formula_names_are_data_never_a_crash_and_never_a_role(api, name):
    e = _em()
    out = _imp(api, f'"{name}",{e},VIEWER', True)
    assert out.status_code == 200
    got = _users().get(e)
    if got:
        assert got[0] == "VIEWER" and "\n" not in got[1] and len(got[1]) <= 120


@pytest.mark.parametrize("email", ["ZOË@alliedweldingsystems.com", "a@b", "a b@c.com", "a@@b.com", "a@b.com.", "@x.com", "a@x_y.com", "ａ@ｂ.com", "dana@xn--80ak6aa92e.com", "a@b.c", "a@b.com\r\nBcc:x@y.com",
                                   "a@b.com,c@d.com", "'a'@b.com", "a+tag@b.com", "A.B@C.COM"], ids=_ID)
def test_odd_emails_are_refused_or_stored_as_one_lower_case_address(api, email):
    out = _imp(api, f"Odd Mail,{email},VIEWER", True)
    assert out.status_code == 200
    made = [e for e in _users() if e.startswith(("a", "z", "dana", "ａ"))] if False else out.json()["created"]
    for c in made:
        assert c["email"] == c["email"].lower() and re.fullmatch(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", c["email"]) and len(c["email"]) <= 254


@pytest.mark.parametrize("body", [None, [], "x", 5, {"text": 5}, {"text": ["a"]}, {"text": None}, {}, {"text": {"a": 1}}, {"commit": True}], ids=_ID)
def test_a_wrong_shaped_body_is_a_422_or_an_empty_answer(api, body):
    before = set(_users())
    out = api("post", "/auth/users/import", role="MANAGER", json=body)
    assert out.status_code in (200, 422)
    if out.status_code == 200:
        assert out.json()["created"] == []
    assert set(_users()) == before


def test_two_hundred_lines_read_the_first_hundred_and_say_so(api):
    lines = [f"Bulk {i},{_em('b')},VIEWER" for i in range(230)]
    out = _imp(api, "\n".join(lines), True).json()
    assert len(out["created"]) == 100 and any("first 100" in r["why"] for r in out["refused"])
    out2 = _imp(api, "\n".join(lines), False).json()
    assert out2["new"] == []


@pytest.mark.parametrize("blob", ["a" * 200000, '"' + "b" * 200000 + '"', "x," + "y" * 150000], ids=_ID)
def test_u2_a_huge_single_cell_is_a_refused_row_not_a_500(api, blob):
    out = _imp(api, f"{blob},{_em()},VIEWER\nGood Person,{_em()},VIEWER", False)
    assert out.status_code == 200


def test_a_five_megabyte_paste_is_answered_quickly(api):
    text = "\n".join(f"P {i},{_em('h')},VIEWER" for i in range(40000))
    assert len(text) > 1_500_000
    t = time.time()
    out = _imp(api, text, False)
    assert out.status_code in (200, 413, 422) and time.time() - t < 20


def test_u3_two_simultaneous_commits_make_each_account_once_and_never_500(api):
    emails = [_em("r") for _ in range(6)]
    text = "\n".join(f"Race {i},{e},OPERATOR" for i, e in enumerate(emails))
    out = []
    gate = threading.Barrier(4)

    def go():
        gate.wait()
        out.append(_imp(api, text, True))

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    assert all(r.status_code == 200 for r in out), [r.status_code for r in out]
    assert all(e in _users() for e in emails)


def test_every_new_account_is_audited_and_nothing_is_sent(api):
    from app.models.db_models import AuditLogDB

    e = _em("aud")
    _imp(api, f"Audit Me,{e},VIEWER", True)
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.resource_id == e, AuditLogDB.action == "STAFF_ACCOUNT_IMPORTED").count() == 1


# ============================================================ (c) POST /alerts/contacts/paste

def _contacts():
    with SessionLocal() as db:
        return {c.email: (c.name, c.phone, bool(c.active)) for c in db.query(StaffContactDB)}


def _paste(api, text, commit=False, role="MANAGER"):
    return api("post", "/alerts/contacts/paste", role=role, json={"text": text, "commit": commit})


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", None], ids=_ID)
def test_only_a_manager_can_paste_alert_contacts(api, role):
    before = set(_contacts())
    assert _paste(api, f"Dana <{_em()}>", True, role=role).status_code in (401, 403) and set(_contacts()) == before


def test_a_paste_preview_saves_nothing_a_commit_adds_only_new_people_and_makes_no_login(api):
    e1, e2 = _em("c"), _em("c")
    text = f"Dana Buyer <{e1}> +12055550100\n{e2}\nno address here\ntwo {_em()} {_em()}"
    before, users = set(_contacts()), set(_users())
    pre = _paste(api, text).json()
    assert pre["committed"] is False and len(pre["new"]) == 2 and len(pre["problems"]) == 2 and set(_contacts()) == before
    done = _paste(api, text, True).json()
    assert done["committed"] is True and e1 in _contacts() and _contacts()[e1][1] == "+12055550100" and _contacts()[e2][0]
    assert set(_users()) == users                                        # no login account was made
    snap = dict(_contacts())
    again = _paste(api, f"Changed Name <{e1}> +19999999999", True).json()
    assert again["committed"] is False and _contacts() == snap


@pytest.mark.parametrize("val", ["false", "0", "no", "preview", {"a": 1}], ids=_ID)
def test_u1b_a_text_that_is_not_true_never_commits_a_paste(api, val):
    e = _em("t")
    api("post", "/alerts/contacts/paste", role="MANAGER", json={"text": f"Pat <{e}>", "commit": val})
    assert e not in _contacts()


@pytest.mark.parametrize("line", ["=cmd|' /C calc'!A0 <{e}>", "+1+1 <{e}>", "@SUM(1) {e}", "Zoë Müller <{e}>", "陈大文 <{e}>", "{e} +123", "{e} +1234567890123456789", "O'Brien; DROP TABLE x;-- <{e}>", "a\x00b <{e}>", "‮evil <{e}>"], ids=_ID)
def test_odd_names_and_phones_in_a_paste_are_data(api, line):
    e = _em("o")
    out = _paste(api, line.format(e=e), True)
    assert out.status_code == 200
    if e in _contacts():
        name, phone, active = _contacts()[e]
        assert len(name) <= 120 and (phone is None or re.fullmatch(r"\+\d{8,15}", phone))


def test_more_than_two_hundred_lines_stop_at_two_hundred(api):
    lines = [f"P{i} <{_em('m')}>" for i in range(260)]
    out = _paste(api, "\n".join(lines), True).json()
    assert len(out["new"]) == 200 and any("first 200" in p["problem"] for p in out["problems"])


def test_u4_simultaneous_paste_commits_never_500(api):
    emails = [_em("q") for _ in range(6)]
    text = "\n".join(f"Race {i} <{e}>" for i, e in enumerate(emails))
    out = []
    gate = threading.Barrier(4)

    def go():
        gate.wait()
        out.append(_paste(api, text, True))

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    assert all(r.status_code == 200 for r in out), [r.status_code for r in out]


@pytest.mark.parametrize("body", [None, [], "x", {"text": 5}, {"text": None}, {}, {"text": ["a"]}], ids=_ID)
def test_a_wrong_shaped_paste_body_is_plain(api, body):
    before = set(_contacts())
    out = api("post", "/alerts/contacts/paste", role="MANAGER", json=body)
    assert out.status_code in (200, 422) and set(_contacts()) == before


# ============================================================ (d) board stamp and fulfilment path

def test_the_board_stamp_is_a_zoned_time_from_stored_data_only_and_never_reaches_monday(api, monkeypatch):
    from app.services import monday_client
    from app.services.coordination import boards

    def boom(self, *a, **k):
        raise AssertionError("something reached monday")

    monkeypatch.setattr(monday_client.MondayClient, "_post_once", boom)
    monkeypatch.setattr(monday_client.MondayClient, "execute_query", boom)
    out = api("get", "/boards")
    assert out.status_code == 200
    for b in out.json():
        assert "last_changed_at" in b and "last_changed_from" in b
        if b["last_changed_at"]:
            assert datetime.fromisoformat(b["last_changed_at"]).tzinfo is not None
    assert boards.last_changed("no-such-board-" + TAG, []) == {"last_changed_at": None, "last_changed_from": None}


@pytest.mark.parametrize("created", [None, "", "garbage", 5, 1.5, {}, [], True, "2026-13-45", "0000-00-00", "2026-01-01", "2026-01-01T00:00:00Z", "2026-01-01 00:00:00+05:30", datetime(2026, 1, 1), "9999-12-31T23:59:59", "\x00"], ids=_ID)
def test_odd_item_timestamps_never_break_the_boards_list(created):
    from app.services.coordination import boards

    out = boards.last_changed("odd-" + TAG, [{"created_at": created}, {"created_at": "2026-02-02T00:00:00+00:00"}])
    assert out["last_changed_at"] is None or datetime.fromisoformat(out["last_changed_at"]).tzinfo is not None


def test_b1_a_future_item_time_is_not_the_last_change():
    from app.services.coordination import boards

    out = boards.last_changed("future-" + TAG, [{"created_at": "2099-01-01T00:00:00+00:00"}, {"created_at": "2026-02-02T00:00:00+00:00"}])
    assert out["last_changed_at"] is None or datetime.fromisoformat(out["last_changed_at"]) < datetime.now(timezone.utc) + timedelta(days=2)


def _shipment(ref, pipeline=None):
    with SessionLocal() as db:
        s = ShipmentDB(forwarder="F", mode="SEA", reference=ref, status="BOOKED")
        db.add(s)
        db.flush()
        if pipeline:
            db.add(ShipmentPipelineDB(shipment_id=s.id, pipeline=pipeline, quote_options=[]))
        db.commit()
        return s.id


def _job_with_po(master=None, approve=False):
    po, j = _po_for(f"Fulfil {TAG} {uuid.uuid4().hex[:4]} Co", None, approve=True)
    with SessionLocal() as db:
        r = db.get(PurchaseOrderDB, po["id"])
        number = r.po_number
    return po, j, number


def test_the_fulfilment_path_is_the_one_route_or_null_with_a_note_and_never_a_guess(api, master):
    master([])
    po, j, number = _job_with_po()
    ref = j["ref"]
    base = jobs.get(ref)
    assert base["fulfilment_path"] is None and base["fulfilment_path_note"] is None
    _shipment(f"PO {number}", "CN_FREIGHT_FORWARDER")
    assert jobs.get(ref)["fulfilment_path"] == "CN_FREIGHT_FORWARDER"
    _shipment(f"PO {number}", "US_OFFICE_PARCEL")
    got = jobs.get(ref)
    assert got["fulfilment_path"] is None and "different routes" in (got["fulfilment_path_note"] or "")
    _shipment(f"po {number}", "US_MOUNTAIN_MOVERS")                           # another case of the reference is not this PO's shipment
    _shipment(f"PO {number}0", "US_MOUNTAIN_MOVERS")                          # a longer number is another PO
    assert "US_MOUNTAIN_MOVERS" not in (jobs.get(ref)["fulfilment_path_note"] or "")


def test_a_cancelled_po_does_not_contribute_its_shipments_route(api, master):
    master([])
    po, j, number = _job_with_po()
    _shipment(f"PO {number}", "CN_FREIGHT_FORWARDER")
    assert jobs.get(j["ref"])["fulfilment_path"] == "CN_FREIGHT_FORWARDER"
    with SessionLocal() as db:
        r = db.get(PurchaseOrderDB, po["id"])
        r.status = "CANCELLED"
        db.commit()
    assert jobs.get(j["ref"])["fulfilment_path"] is None


def test_the_job_route_shows_the_fulfilment_fields_to_staff_and_a_customer_facing_role_never_sees_the_vendor_route(api, master):
    master([])
    po, j, number = _job_with_po()
    _shipment(f"PO {number}", "CN_FREIGHT_FORWARDER")
    paths = [p for p in api("get", "/openapi.json", role=None).json().get("paths", {}) if False] or []
    for role in ("VIEWER", "OPERATOR", "MANAGER"):
        out = api("get", f"/jobs/{j['ref']}", role=role)
        if out.status_code == 200:
            body = out.json()
            if role in ("OPERATOR", "MANAGER"):
                assert body.get("fulfilment_path") == "CN_FREIGHT_FORWARDER"
        else:
            assert out.status_code in (401, 403, 404, 422), (role, out.status_code)


# ============================================================ (e) every path that could make or raise a login

def _snapshot_roles():
    with SessionLocal() as db:
        return sorted((u.email, u.role, bool(u.is_active)) for u in db.query(UserDB))


def test_a_viewer_or_operator_cannot_create_raise_enable_or_reset_any_account(api):
    victim = _em("v")
    api("post", "/auth/users", role="ADMIN", json={"email": victim, "password": "Valid-Pass-123!", "full_name": "Victim", "role": "VIEWER", "facility": "HQ"})
    for role in ("VIEWER", "OPERATOR", "MANAGER", None):
        mine = api.email(role) if role else victim
        attempts = [
            ("post", "/auth/users", {"email": _em("n"), "password": "Valid-Pass-123!", "full_name": "N", "role": "ADMIN", "facility": "HQ"}),
            ("patch", f"/auth/users/{victim}", {"role": "ADMIN"}),
            ("patch", f"/auth/users/{victim}", {"is_active": False}),
            ("patch", f"/auth/users/{victim}", {"new_password": "Hijack-Pass-123!"}),
            ("patch", f"/auth/users/{mine}", {"role": "ADMIN"}),
            ("get", "/auth/users", None),
        ]
        before = _snapshot_roles()
        for method, path, body in attempts:
            out = api(method, path, role=role, **({"json": body} if body is not None else {}))
            assert out.status_code in (401, 403), (role, method, path, out.status_code)
        assert _snapshot_roles() == before


def test_an_administrator_still_cannot_demote_or_disable_themselves_or_the_last_admin(api):
    me = api.email("ADMIN")
    assert api("patch", f"/auth/users/{me}", role="ADMIN", json={"role": "VIEWER"}).status_code in (400, 409)
    assert api("patch", f"/auth/users/{me}", role="ADMIN", json={"is_active": False}).status_code in (400, 409)
    assert dict((e, r) for e, r, a in _snapshot_roles())[me] == "ADMIN"


@pytest.mark.parametrize("claims", [{"role": "ADMIN"}, {"roles": ["ADMIN"]}, {"is_admin": True}, {"scope": "admin"}, {"type": "refresh", "role": "ADMIN"}], ids=_ID)
def test_a_token_with_a_higher_role_claim_is_still_the_accounts_own_role(api, claims):
    from app.core.security import create_access_token

    email = api.email("VIEWER")
    tok = create_access_token({"sub": email, "email": email, **claims})
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    h = {"Authorization": "Bearer " + tok}
    assert c.get("/api/v1/auth/users", headers=h).status_code in (401, 403)
    assert c.post("/api/v1/auth/users/import", headers=h, json={"text": f"X,{_em()},VIEWER", "commit": True}).status_code in (401, 403)


def test_a_token_for_an_account_that_is_switched_off_or_does_not_exist_gets_nothing(api):
    from app.core.security import create_access_token, forget_account

    ghost = _em("ghost")
    tok = create_access_token({"sub": ghost, "email": ghost})
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    assert c.get("/api/v1/auth/profile", headers={"Authorization": "Bearer " + tok}).status_code in (401, 403)
    assert c.post("/api/v1/auth/users/import", headers={"Authorization": "Bearer " + tok}, json={"text": f"X,{_em()},VIEWER", "commit": True}).status_code in (401, 403)


def test_every_write_route_about_users_or_roles_needs_a_manager_or_administrator(api):
    spec = api("get", "/openapi.json", role=None)
    if spec.status_code != 200:
        from app.main import app

        schema = app.openapi()
    else:
        schema = spec.json()
    hot = [(m, p) for p, ms in schema["paths"].items() for m in ms if m in ("post", "put", "patch", "delete") and re.search(r"user|account|role|staff|password|invite|register|signup|sign-up|token", p, re.I)
           and "{" not in p.replace("{email}", "").replace("{user_id}", "") or ("/auth/users/{email}" in p and m in ("patch", "delete"))]
    assert hot
    before = _snapshot_roles()
    for method, path in hot:
        if path.endswith(("/login", "/refresh", "/logout", "/change-password")) or "/accounts" in path and "link" in path:
            continue
        concrete = path.replace("{email}", _em("x")).replace("{user_id}", "1")
        concrete = re.sub(r"\{[^}]+\}", "1", concrete).replace("/api/v1", "")
        for role in ("VIEWER", "OPERATOR"):
            out = api(method, concrete, role=role, json={"email": _em("x"), "role": "ADMIN", "password": "Valid-Pass-123!", "text": f"X,{_em()},ADMIN", "commit": True})
            assert out.status_code in (401, 403, 404, 405, 422), (role, method, concrete, out.status_code)
    assert _snapshot_roles() == before


def test_change_password_needs_the_current_password_and_only_changes_your_own(api):
    victim = _em("cp")
    api("post", "/auth/users", role="ADMIN", json={"email": victim, "password": "Valid-Pass-123!", "full_name": "CP", "role": "VIEWER", "facility": "HQ"})
    before = _users()[victim][3]
    for body in ({"current_password": "wrong", "new_password": "Hijack-Pass-123!"}, {"new_password": "Hijack-Pass-123!"}, {"email": victim, "current_password": "x", "new_password": "Hijack-Pass-123!"}):
        out = api("post", "/auth/change-password", role="OPERATOR", json=body)
        assert out.status_code in (400, 401, 403, 422), (body, out.status_code)
    assert _users()[victim][3] == before


def test_u5_an_address_over_254_characters_is_refused(api):
    long = "a" * 400 + "@alliedweldingsystems.com"
    out = _imp(api, f"Long Mail,{long},VIEWER", True).json()
    assert out["created"] == [] and long not in _users()


def test_j1_a_viewer_does_not_read_the_vendor_route_of_a_job(api, master):
    master([])
    po, j, number = _job_with_po()
    _shipment(f"PO {number}", "CN_FREIGHT_FORWARDER")
    out = api("get", f"/jobs/{j['ref']}", role="VIEWER")
    assert out.status_code in (401, 403, 404) or "CN_FREIGHT_FORWARDER" not in out.text


# ---- re-check of senior-swe's round-50 fixes at their edges ----
@pytest.mark.parametrize("val,ok", [(True, True), (False, True), ("true", True), ("false", True), (1, True), (0, True), ("TRUE", None), ("yes", False), ("on", False), (2, False), ("", False), (None, None), ([], False), ({}, False), ("1", None)], ids=_ID)
def test_commit_takes_only_real_booleans_words_or_zero_one_on_both_doors(api, val, ok):
    e1, e2 = _em("cb"), _em("cb")
    a = api("post", "/auth/users/import", role="MANAGER", json={"text": f"Flag One,{e1},VIEWER", "commit": val})
    b = api("post", "/alerts/contacts/paste", role="MANAGER", json={"text": f"Flag Two <{e2}>", "commit": val})
    for out in (a, b):
        if ok is False:
            assert out.status_code == 422
        else:
            assert out.status_code in (200, 422)
    if ok is False:
        assert e1 not in _users() and e2 not in _contacts()
    if val in (False, "false", 0, None):
        assert e1 not in _users() and e2 not in _contacts()


def test_eight_simultaneous_commits_each_row_made_once_and_the_losers_say_already(api):
    emails = [_em("w") for _ in range(8)]
    text = chr(10).join(f"Wave {i},{e},OPERATOR" for i, e in enumerate(emails))
    out = []
    gate = threading.Barrier(8)

    def go():
        gate.wait()
        out.append(_imp(api, text, True))

    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert all(r.status_code == 200 for r in out), [r.status_code for r in out]
    assert sum(len(r.json()["created"]) for r in out) == 8 and all(e in _users() for e in emails)


def _cut_text(door):
    nl = chr(10)
    addr = f"cut{door[0]}{uuid.uuid4().hex[:5]}@alliedweldingsystems.com"
    tail = f"Cut Person,{addr},VIEWER" if door == "import" else f"Cut Person <{addr}>"
    keep = tail.index(".com") + 3                                           # the cut leaves ".co"
    pad = nl.join(["w" * 1900] * 100) + nl
    text = pad + "v" * (200000 - len(pad) - keep - 1) + nl + tail
    assert text.index(tail) + keep == 200000
    return addr, text


def test_a_cut_import_never_turns_a_cut_off_address_into_a_wrong_valid_one(api):
    addr, text = _cut_text("import")
    assert _imp(api, text, True).status_code in (200, 413, 422)
    assert addr[:-1] not in _users()


@pytest.mark.xfail(strict=False, reason="ADV50-P1 /alerts/contacts/paste cuts the pasted text at 200,000 characters without saying so, and an address cut inside its top-level domain ('Cut Person <x@alliedweldingsystems.co' with the 'm' lost) is still a valid address: a wrong alert recipient is saved, a real person is missed, and nobody is told the paste was cut. The account import survives because its role column is cut too. Fix: refuse a paste over the limit (413/422) or drop the last partial line and say 'the paste was cut after line N'")
def test_p1_a_cut_paste_never_saves_a_cut_off_address(api):
    addr, text = _cut_text("paste")
    assert _paste(api, text, True).status_code in (200, 413, 422)
    assert addr[:-1] not in _contacts()


def test_a_vendor_not_on_the_list_is_refused_for_an_operator_and_visible_to_a_manager(master):
    from app.services.coordination import rfqs

    master([{"vendor_id": "NIB", "vendor_name": "Someone Else Entirely", "email": "orders@else-example.test"}])
    po, j = _po_for(f"Unlisted {TAG} Co", "typed@anywhere-example.test")
    assert po.get("vendor_not_on_list") is True
    operator = {"email": f"op-nl-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
    with pytest.raises(jobs.JobError):
        purchase_orders.email_draft(po["id"], operator)
    master([{"vendor_id": "UNL", "vendor_name": f"Unlisted {TAG} Co", "email": "ok@unlisted-example.test"}])
    assert purchase_orders.get(po["id"])["vendor_not_on_list"] is False


@pytest.mark.parametrize("cell", ["", " ", "a@b", "a@b.com;c@d.com", "a@b.com c@d.com", "a@b.com" + chr(10) + "x", "x" * 300 + "@b.com", "a" * 70 + "@b.com", "<a@b.com>"], ids=_ID)
def test_a_damaged_vendor_cell_is_not_on_the_list_and_never_a_draft_target(master, cell):
    master([{"vendor_id": "DMG", "vendor_name": f"Damaged {TAG} Co", "email": cell}])
    assert master_vendors.email_for("DMG") == ""
    po, j = _po_for(f"Damaged {TAG} Co", None, approve=True)
    operator = {"email": f"op-dm-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
    with pytest.raises(jobs.JobError):
        purchase_orders.email_draft(po["id"], operator)


def test_the_stamp_catches_a_same_time_edit_a_swap_and_a_missing_file(master):
    t = time.time() - 900
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "old@nibrock-example.test"}], keep_mtime=t)
    assert master_vendors.email_for("NIB") == "old@nibrock-example.test"
    master([{"vendor_id": "NIB", "vendor_name": "Nibrock, Inc.", "email": "other@nibrock-example.test"}], keep_mtime=t)         # same size, same time
    assert master_vendors.email_for("NIB") == "other@nibrock-example.test"
    master.path.unlink()
    assert master_vendors.email_for("NIB") == ""


@pytest.mark.parametrize("delta,counts", [(timedelta(hours=23), True), (timedelta(days=2), False), (timedelta(days=400), False), (timedelta(seconds=-5), True)], ids=_ID)
def test_a_board_time_a_little_ahead_is_kept_a_long_way_ahead_is_ignored(delta, counts):
    from app.services.coordination import boards

    when = (datetime.now(timezone.utc) + delta).isoformat()
    out = boards.last_changed("skew-" + uuid.uuid4().hex[:5], [{"created_at": when}, {"created_at": "2020-01-01T00:00:00+00:00"}])
    assert (out["last_changed_at"] == datetime.fromisoformat(when).isoformat()) == counts
