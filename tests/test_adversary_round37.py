"""Round 37 (adversary): wave 0 of the build list: the Sage quote import file rebuilt on the real header (69 columns) and the per-item hand-set final price with a note. Temp DB and files only; the template read
is the shipped header file; nothing is sent or written to Sage/monday and no real export is opened. xfail(strict=False, reason="ADV37-Tn ...") marks holes."""
import csv
import io
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB
from app.services import customer_quote, quote_sheets
from app.services.coordination import rfqs
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
ADMIN = {"email": f"admin37-{TAG}@alliedweldingsystems.com", "role": "ADMIN"}
BOSS = {"email": f"boss37-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
APPROVER = {"email": f"approver37-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
OPER = {"email": f"op37-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a37-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    return call


@pytest.fixture()
def csv_on(monkeypatch):
    monkeypatch.setattr(settings, "SAGE_QUOTE_CSV_ENABLED", True)
    monkeypatch.setattr(settings, "SAGE_QUOTE_SALES_TAX_ID", "EXEMPT")
    monkeypatch.setattr(settings, "SAGE_QUOTE_EXEMPT_TAX_IDS", "EXEMPT")
    monkeypatch.setattr(settings, "SAGE_QUOTE_AR_ACCOUNT", "11000")


def _sheet(items=None, customer=None, approve=True, picks=None):
    items = items or [{"description": "Flex hose 5in x 120in", "quantity": "2", "unit_cost": "100", "vendor": "V37", "origin": "US", "weight": "10", "item_id": "PIPE"}]
    r = rfqs.create({"customer": customer or f"Orlo Plastics {TAG}", "contact_email": f"b{uuid.uuid4().hex[:4]}@orlo-example.test", "subject": f"q37 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    s = quote_sheets.create({"items": items, "freight": "20", "rfq_id": r["id"]}, ADMIN)
    sid = s["id"]
    if approve:
        v = quote_sheets.view(sid, ADMIN)
        for it in v["items"]:
            quote_sheets.pick(sid, it["item"], it["options"][0]["multiplier"], ADMIN)
        quote_sheets.approve(sid, ADMIN)
    return sid, r


def _rows(sid):
    out = customer_quote.sage_quote_csv(sid)
    rows = list(csv.reader(io.StringIO(out["csv"])))
    return out, rows[0], rows[1:]


def _col(head, name):
    return [h.casefold() for h in head].index(name)


# =============================================================== the Sage quote import file

def test_the_csv_is_off_by_default_for_every_role_and_both_routes(api):
    sid, r = _sheet()
    assert settings.SAGE_QUOTE_CSV_ENABLED is False
    for path in (f"/quote-sheets/{sid}/sage-quote-csv", f"/quote-sheets/{sid}/sage-quote.csv"):
        assert api("get", path, role=None).status_code in (401, 403)
        assert api("get", path, role="VIEWER").status_code == 403
        for role in ("OPERATOR", "MANAGER", "ADMIN"):
            out = api("get", path, role=role)
            assert out.status_code == 403 and "switched off" in out.json()["detail"]


def test_when_enabled_every_row_is_a_quote_with_the_right_width_count_and_ar_amount(csv_on):
    sid, r = _sheet(items=[{"description": "Flex hose", "quantity": "2", "unit_cost": "100", "vendor": "V", "origin": "US", "weight": "1", "item_id": "PIPE"},
                           {"description": "Bracket", "quantity": "3", "unit_cost": "55.55", "vendor": "V", "origin": "US", "weight": "1", "item_id": "FAB-WORK"}])
    out, head, rows = _rows(sid)
    assert len(head) == 69 and out["rows"] == len(rows) >= 2 and out["banner"].upper().startswith("TEST IN SAGE")
    assert all(len(x) == 69 for x in rows)
    q, n, ar, amt = _col(head, "quote"), _col(head, "number of distributions"), _col(head, "accounts receivable amount"), _col(head, "amount")
    assert all(x[q] == "TRUE" for x in rows) and all(x[n] == str(len(rows)) for x in rows)
    total = sum(Decimal(x[amt]) for x in rows)
    assert all(Decimal(x[ar]) == -total for x in rows) and total < 0
    assert out["file_name"].startswith("TEST-ONLY") and out["csv"].count("\r\n") == len(rows) + 1


@pytest.mark.parametrize("mutate,why", [({"item_id": ""}, "no item id"), ({"item_id": "NOPE-ITEM"}, "unknown item id"), ({"item_id": "pipe"}, "ok-lowercase")], ids=["blank", "unknown", "lower"])
def test_an_item_the_sage_map_does_not_know_refuses_the_whole_file(csv_on, mutate, why):
    it = {"description": "Flex hose", "quantity": "2", "unit_cost": "100", "vendor": "V", "origin": "US", "weight": "1", "item_id": "PIPE"}
    it.update(mutate)
    sid, r = _sheet(items=[it])
    if why == "ok-lowercase":
        assert customer_quote.sage_quote_csv(sid)["rows"] >= 1
        return
    with pytest.raises(customer_quote.QuoteError) as e:
        customer_quote.sage_quote_csv(sid)
    assert e.value.status == 409 and isinstance(e.value.message, str)


@pytest.mark.parametrize("tax", ["TX-8", "tx-8", "CITY", " Sales Tax "], ids=range(4))
def test_a_taxed_sales_tax_id_refuses_the_file_with_a_plain_sentence(monkeypatch, tax):
    monkeypatch.setattr(settings, "SAGE_QUOTE_CSV_ENABLED", True)
    monkeypatch.setattr(settings, "SAGE_QUOTE_SALES_TAX_ID", tax)
    sid, r = _sheet()
    with pytest.raises(customer_quote.QuoteError) as e:
        customer_quote.sage_quote_csv(sid)
    assert e.value.status == 409 and "no tax" in e.value.message.lower()


def test_t1_the_file_checks_the_customers_own_tax_status(monkeypatch):
    monkeypatch.setattr(settings, "SAGE_QUOTE_CSV_ENABLED", True)
    monkeypatch.setattr(settings, "SAGE_QUOTE_SALES_TAX_ID", "")
    sid, r = _sheet(customer="Taxed Texas Customer LLC")
    try:
        out = customer_quote.sage_quote_csv(sid)
    except customer_quote.QuoteError:
        return
    assert out.get("left_blank") and any("tax" in str(x).lower() for x in out["left_blank"]) or "tax" in out["note"].lower()


EVIL = ['=HYPERLINK("http://evil.example/x","click") plate', "+SUM(1+1) plate", "-2+3 plate", "@SUM(A1) plate", '\t=1+1 plate', 'Plate 5" x 10", "quoted", with, commas', "Line one\nLine two\r\nLine three", "=cmd|' /C calc'!A0",
        "‮=evil", "Plate\u0000null", "Tab\tinside"]


@pytest.mark.parametrize("desc", EVIL, ids=range(len(EVIL)))
def test_descriptions_cannot_inject_formulas_quotes_or_extra_lines(csv_on, desc):
    sid, r = _sheet(items=[{"description": desc, "quantity": "2", "unit_cost": "100", "vendor": "V", "origin": "US", "weight": "1", "item_id": "PIPE"}])
    out, head, rows = _rows(sid)
    d = _col(head, "description")
    assert len(rows) >= 1 and all(len(x) == 69 for x in rows)
    for x in rows:
        v = x[d]
        assert "\n" not in v and "\r" not in v and '"' not in v and not v.lstrip("'")[:1] in ("=",) or v.startswith("'")
        assert not (v[:1] in ("=", "+", "@", "\t") and not v.startswith("'"))
    raw_lines = out["csv"].split("\r\n")
    assert len([ln for ln in raw_lines if ln]) == len(rows) + 1


@pytest.mark.parametrize("customer", ['=HYPERLINK("http://x.example","y") Co', "+1 Corp", '"Quoted" Name, Inc'], ids=range(3))
def test_a_hostile_customer_name_cannot_break_the_row_or_become_a_formula(csv_on, customer):
    sid, r = _sheet(customer=customer)
    out, head, rows = _rows(sid)
    c = _col(head, "customer name")
    assert all(len(x) == 69 for x in rows) and all("\n" not in x[c] and not (x[c][:1] in ("=", "+", "@") and not x[c].startswith("'")) for x in rows)


def test_c1_a_customer_name_with_a_line_break_cannot_split_the_row(csv_on):
    sid, r = _sheet(customer="Line\nBreak Ltd")
    out, head, rows = _rows(sid)
    assert all(chr(10) not in x[_col(head, "customer name")] for x in rows) and len([ln for ln in out["csv"].split(chr(13) + chr(10)) if ln]) == len(rows) + 1


def test_s1_the_rows_carry_a_test_marker(csv_on):
    sid, r = _sheet()
    out, head, rows = _rows(sid)
    body = out["csv"].upper().replace(out["file_name"].upper(), "")
    assert "TEST" in body


def test_a_template_missing_a_required_column_or_the_quote_column_is_refused_and_nothing_is_written(csv_on, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DB_DIR", tmp_path / "db")
    folder = tmp_path / "db" / "sage_templates"
    folder.mkdir(parents=True)
    tpl = folder / "sales_journal_quote.csv"
    sid, r = _sheet()
    tpl.write_text("x\n", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.rglob("*"))
    for header in ("Customer ID,Invoice/CM #,Date,Quote #,Description\n", "Customer ID,Quote,Quote #,Invoice/CM #,Amount\n", "Quote,Quote #,Amount,Accounts Receivable Amount,Number of Distributions\n"):
        tpl.write_text(header, encoding="utf-8")
        try:
            out = customer_quote.sage_quote_csv(sid)
        except customer_quote.QuoteError as e:
            assert e.status in (409, 500) and isinstance(e.message, str)
        else:
            _h, rows = list(csv.reader(io.StringIO(out["csv"])))[0], list(csv.reader(io.StringIO(out["csv"])))[1:]
            assert all(r_[[h.casefold() for h in _h].index("quote")] == "TRUE" for r_ in rows)
    after = sorted(p.name for p in tmp_path.rglob("*"))
    assert [n for n in after if n not in before] == []


def test_the_file_is_staff_only_and_needs_an_approved_sheet(api, csv_on):
    sid, r = _sheet()
    open_sheet, _r = _sheet(approve=False)
    assert api("get", f"/quote-sheets/{sid}/sage-quote-csv", role="VIEWER").status_code == 403
    ok = api("get", f"/quote-sheets/{sid}/sage-quote-csv", role="OPERATOR")
    assert ok.status_code == 200 and ok.json()["rows"] >= 1
    assert api("get", f"/quote-sheets/{open_sheet}/sage-quote-csv", role="OPERATOR").status_code == 409
    dl = api("get", f"/quote-sheets/{sid}/sage-quote.csv", role="OPERATOR")
    assert dl.status_code == 200 and "TEST-ONLY" in dl.headers.get("content-disposition", "").upper()


# =============================================================== the hand-set final price

def _approver(monkeypatch):
    monkeypatch.setattr(settings, "QUOTE_APPROVERS", APPROVER["email"])


def _open_sheet():
    sid, r = _sheet(approve=False)
    v = quote_sheets.view(sid, ADMIN)
    return sid, v["items"][0]["options"][0]


@pytest.mark.parametrize("price,note,ok", [("500.00", "customer asked for round number", True), ("500", "ok!!", True), ("$1,000.50", "owner agreed", True), ("500.00", "", False), ("500.00", "   ", False), ("500.00", "abc", False),
                                           ("0", "free sample as discussed", False), ("-5", "credit as discussed", False), ("NaN", "typo here", False), ("Infinity", "typo here", False), ("1e999", "typo here", False),
                                           ("abc", "typo here", False), ("99999999", "way too high", False), ("", "no price just note", True)], ids=range(14))
def test_the_final_price_needs_a_note_and_must_be_a_sane_positive_number(price, note, ok):
    sid, opt = _open_sheet()
    try:
        quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price=price or None, note=note)
    except quote_sheets.QuoteError as e:
        assert not ok, (price, note, e.message)
        assert e.status in (409, 422) and isinstance(e.message, str)
    else:
        assert ok, (price, note)


def test_only_approvers_and_admins_can_set_it_the_override_is_audited_and_reaches_the_customer_quote(api, monkeypatch):
    _approver(monkeypatch)
    sid, opt = _open_sheet()
    body = {"item": 1, "multiplier": opt["multiplier"], "price": "321.00", "note": "round number agreed by phone"}
    assert api("post", f"/quote-sheets/{sid}/pick", role=None, json=body).status_code in (401, 403)
    for role in ("VIEWER", "OPERATOR", "MANAGER"):
        assert api("post", f"/quote-sheets/{sid}/pick", role=role, json=body).status_code == 403, role
    assert api("post", f"/quote-sheets/{sid}/pick", role="ADMIN", json=body).status_code == 200
    with SessionLocal() as db:
        picked = [a for a in db.query(AuditLogDB).filter(AuditLogDB.action == "QUOTE_PRICE_PICKED", AuditLogDB.resource_id == str(sid)).all()]
    assert picked and "321" in (picked[-1].detail or "")
    quote_sheets.approve(sid, ADMIN)
    q = customer_quote.build(sid)
    assert q["items"][0]["amount"] == "321.00" and q["total"] == "321.00"


def test_a1_the_audit_entry_carries_the_reason(monkeypatch):
    sid, opt = _open_sheet()
    quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price="321.00", note="round number agreed by phone")
    with SessionLocal() as db:
        d = [a.detail or "" for a in db.query(AuditLogDB).filter(AuditLogDB.action == "QUOTE_PRICE_PICKED", AuditLogDB.resource_id == str(sid)).all()]
    assert any("round number agreed by phone" in x for x in d)


@pytest.mark.parametrize("price", ["0.01", "1.00"], ids=range(2))
def test_p1_a_price_far_below_cost_is_refused_or_needs_a_manager(price):
    sid, opt = _open_sheet()
    with pytest.raises(quote_sheets.QuoteError):
        quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price=price, note="because")


def test_the_override_cannot_be_changed_after_approval_and_a_reopen_clears_it():
    sid, opt = _open_sheet()
    quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price="300.00", note="agreed with the owner")
    quote_sheets.approve(sid, ADMIN)
    with pytest.raises(quote_sheets.QuoteError) as e:
        quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price="1.50", note="sneaky change after approval")
    assert e.value.status == 409
    assert customer_quote.build(sid)["total"] == "300.00"
    quote_sheets.reopen(sid, "owner wants another price", BOSS)
    with pytest.raises(customer_quote.QuoteError):
        customer_quote.build(sid)
    v = quote_sheets.view(sid, ADMIN)
    assert not (v.get("picks") or {})


def test_changing_the_items_after_an_override_clears_the_pick_so_a_stale_price_never_prints():
    sid, opt = _open_sheet()
    quote_sheets.pick(sid, 1, opt["multiplier"], ADMIN, price="300.00", note="agreed with the owner")
    quote_sheets.update(sid, {"items": [{"description": "Flex hose", "quantity": "10", "unit_cost": "100", "vendor": "V37", "origin": "US", "weight": "10", "item_id": "PIPE"}]}, ADMIN)
    v = quote_sheets.view(sid, ADMIN)
    assert not (v.get("picks") or {}), "the old hand-set price must not survive a change of quantity"
    with pytest.raises(quote_sheets.QuoteError):
        quote_sheets.approve(sid, ADMIN)
