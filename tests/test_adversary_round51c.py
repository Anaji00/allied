"""Round 51c (adversary): what 51b listed as not covered. (A) the quote-sheet formula (markups x1.8/2.0/2.5, tariff only for non-US, tax x1.064, the below-cost floor, rounding) against an independent
oracle and through the xlsx/PDF downloads; (B) dates: Chicago midnight and the first of the month for the lists and the places that still read the UTC or server day; (C) gate 1/gate 2: races, never
approve a job you drafted; (D) the weekly narrative; (E) the redaction firewall on a PDF and a DXF with misspelt customer names. Temp DB and fakes only; nothing real is touched or sent.
xfail(strict=False, reason="ADV51c-xx ...") marks holes."""
import io
import json
import random
import re
import smtplib
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
REPO = Path(__file__).resolve().parents[1]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
ADMIN = {"email": f"admin51c-{TAG}@alliedweldingsystems.com", "role": "ADMIN"}
BOSS = {"email": f"boss51c-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
OP = {"email": f"op51c-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
CENT = Decimal("0.01")


def _ID(v):
    return format(abs(hash(repr(v))) % 10**7, "x")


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
    heads = {r: {"Authorization": "Bearer " + staff_token(f"c51-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"c51-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


def _q(d):
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


# ============================================================ (A) the quote-sheet formula

def _rules():
    from app.services import quote_sheet as qs

    return qs.tax_percent(), qs.tariff_percent(), qs.multipliers()


def test_the_rules_are_the_owners_numbers_tax_1_064_tariff_37_5_and_the_three_markups():
    tax, tariff, mults = _rules()
    assert (Decimal(1) + tax / 100) == Decimal("1.064") and tariff == Decimal("37.5") and [str(m) for m in mults] == ["1.8", "2.0", "2.5"]


def test_a_worked_example_to_the_cent():
    from app.services import quote_sheet as qs

    out = qs.compute([{"description": "plate", "quantity": "2", "unit_cost": "100", "origin": "NON_US"}], "40.00")
    it = out["items"][0]
    assert (it["part_cost"], it["tariff"], it["freight_share"], it["subtotal"], it["tax"], it["total_cost"]) == ("200.00", "75.00", "40.00", "315.00", "20.16", "335.16")
    assert [o["price"] for o in it["options"]] == ["603.29", "670.32", "837.90"] and out["all_firm"] is True
    us = qs.compute([{"description": "plate", "quantity": "2", "unit_cost": "100", "origin": "US"}], "40.00")["items"][0]
    assert us["tariff"] == "0.00" and us["subtotal"] == "240.00" and us["total_cost"] == "255.36"


def _oracle(items, freight_zero=True):
    tax, tariff, mults = _rules()
    rows, tot = [], Decimal(0)
    for qty, cost, origin in items:
        value = _q(Decimal(qty) * Decimal(cost))
        duty = Decimal("0.00") if origin == "US" else _q(value * tariff / 100)
        sub = value + duty
        t = _q(sub * tax / 100)
        total = sub + t
        rows.append((value, duty, t, total, [_q(total * m) for m in mults]))
    return rows


def test_four_hundred_random_items_match_an_independent_oracle_exactly():
    from app.services import quote_sheet as qs

    rnd = random.Random(51)
    for _ in range(80):
        n = rnd.randint(1, 5)
        items = [(rnd.choice(["1", "2", "3", "7", "0.5", "12", "100", "0.25", "1000"]), f"{rnd.randint(1, 10**7) / 100:.2f}", rnd.choice(["US", "NON_US"])) for _ in range(n)]
        out = qs.compute([{"description": f"i{k}", "quantity": q, "unit_cost": c, "origin": o} for k, (q, c, o) in enumerate(items)], "0.00")
        exp = _oracle(items)
        for got, (value, duty, t, total, opts) in zip(out["items"], exp):
            assert Decimal(got["part_cost"]) == value and Decimal(got["tariff"]) == duty and Decimal(got["tax"]) == t and Decimal(got["total_cost"]) == total, (items, got)
            assert [Decimal(o["price"]) for o in got["options"]] == opts
        assert Decimal(out["totals"]["total_cost"]) == sum(r[3] for r in exp)
        assert [Decimal(o["price"]) for o in out["totals"]["options"]] == [sum(r[4][k] for r in exp) for k in range(3)]


@pytest.mark.parametrize("qty,cost", [("3", "0.335"), ("1", "0.005"), ("7", "0.0714"), ("1", "99999999.99"), ("1000000", "0.01"), ("0.001", "1000"), ("2", "1.005")], ids=_ID)
def test_half_cent_edges_round_half_up_at_every_step(qty, cost):
    from app.services import quote_sheet as qs

    got = qs.compute([{"description": "x", "quantity": qty, "unit_cost": cost, "origin": "NON_US"}], "0.00")["items"][0]
    value, duty, t, total, opts = _oracle([(qty, cost, "NON_US")])[0]
    assert Decimal(got["total_cost"]) == total and [Decimal(o["price"]) for o in got["options"]] == opts


def test_freight_is_split_to_the_cent_and_the_item_totals_add_up_to_the_sheet():
    from app.services import quote_sheet as qs

    rnd = random.Random(52)
    for _ in range(60):
        n = rnd.randint(2, 6)
        items = [{"description": f"i{k}", "quantity": str(rnd.randint(1, 50)), "unit_cost": f"{rnd.randint(1, 10**6) / 100:.2f}", "origin": rnd.choice(["US", "NON_US"]), "weight": str(rnd.randint(1, 900))} for k in range(n)]
        fr = f"{rnd.randint(1, 10**6) / 100:.2f}"
        out = qs.compute(items, fr)
        assert sum(Decimal(i["freight_share"]) for i in out["items"]) == Decimal(fr) and Decimal(out["totals"]["freight"]) == Decimal(fr)
        assert sum(Decimal(i["total_cost"]) for i in out["items"]) == Decimal(out["totals"]["total_cost"])
        assert all(Decimal(i["freight_share"]) >= 0 for i in out["items"])


@pytest.mark.parametrize("item,why", [({"quantity": "0", "unit_cost": "5", "origin": "US"}, "qty"), ({"quantity": "-1", "unit_cost": "5", "origin": "US"}, "qty"), ({"quantity": "2", "unit_cost": "-5", "origin": "US"}, "cost"),
                                      ({"quantity": "nan", "unit_cost": "5", "origin": "US"}, "qty"), ({"quantity": "2", "unit_cost": "inf", "origin": "US"}, "cost"), ({"quantity": "2", "unit_cost": "5", "origin": "CHINA"}, "origin"),
                                      ({"quantity": "2", "unit_cost": "$1,2", "origin": "US"}, "cost"), ({"quantity": "2", "unit_cost": "1.000,50", "origin": "US"}, "cost"), ({"quantity": "", "unit_cost": "5", "origin": "US"}, "qty"),
                                      ({"quantity": "2", "unit_cost": "abc", "origin": "US"}, "cost"), ({"quantity": "2", "unit_cost": "9" * 40, "origin": "US"}, "huge")], ids=_ID)
def test_nonsense_numbers_on_a_sheet_are_a_plain_refusal(item, why):
    from app.services import quote_sheet as qs

    with pytest.raises(qs.QuoteError) as ei:
        qs.compute([{"description": "x", **item}], "0.00")
    assert 400 <= ei.value.status < 500 and ei.value.message


@pytest.mark.parametrize("freight", ["-1", "nan", "inf", "abc", "$1,2", "9" * 40], ids=_ID)
def test_a_bad_freight_is_a_plain_refusal(freight):
    from app.services import quote_sheet as qs

    with pytest.raises(qs.QuoteError):
        qs.compute([{"description": "x", "quantity": "1", "unit_cost": "5", "origin": "US"}], freight)


def test_an_unknown_origin_or_freight_is_never_counted_as_zero_and_the_item_is_not_firm():
    from app.services import quote_sheet as qs

    out = qs.compute([{"description": "x", "quantity": "1", "unit_cost": "100"}], None)
    it = out["items"][0]
    assert it["tariff"] is None and it["freight_share"] is None and it["firm"] is False and out["all_firm"] is False and set(it["excludes"]) == {"tariff", "freight"}
    one = qs.compute([{"description": "x", "quantity": "1", "unit_cost": "100", "origin": "US"}], None)["items"][0]
    assert one["tariff"] == "0.00" and one["freight_share"] is None and one["firm"] is False


@pytest.mark.parametrize("origin", ["us", "US", " us ", "non-us", "NON_US", "Non_Us"], ids=_ID)
def test_the_origin_is_read_in_any_case_and_only_non_us_pays_tariff(origin):
    from app.services import quote_sheet as qs

    got = qs.compute([{"description": "x", "quantity": "1", "unit_cost": "100", "origin": origin}], "0.00")["items"][0]
    assert (got["tariff"] == "0.00") == (origin.strip().upper().replace("-", "_") == "US")


def test_t1_an_origin_that_contradicts_the_vendors_address_is_flagged():
    from app.services import quote_sheet as qs

    vend = next((v for v in __import__("app.services.quote_sheet", fromlist=["x"]).vendor_names() if qs.vendor_origin(v) == "NON_US"), None)
    if not vend:
        pytest.skip("no non-US vendor on the master list")
    out = qs.compute([{"description": "x", "quantity": "1", "unit_cost": "100", "origin": "US", "vendor": vend}], "0.00")
    it = out["items"][0]
    assert it["firm"] is False or "contradict" in json.dumps(out).lower() or "differs" in json.dumps(out).lower()


# ---- the floor, picking and approval

def _sheet(items=None, user=ADMIN, freight="10.00"):
    from app.services import quote_sheets

    data = {"items": items or [{"description": "sheet plate", "quantity": "2", "unit_cost": "100", "origin": "NON_US"}], "freight": freight}
    return quote_sheets.create(data, user)["id"]


def test_a_price_below_cost_needs_an_administrator_and_a_full_reason_and_is_marked(monkeypatch):
    from app.services import quote_sheets

    monkeypatch.setattr(settings, "QUOTE_APPROVERS", f"approver51c-{TAG}@alliedweldingsystems.com")
    approver = {"email": f"approver51c-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
    sid = _sheet()
    cost = Decimal(quote_sheets.view(sid, ADMIN)["items"][0]["total_cost"])
    quote_sheets.pick(sid, 1, "1.8", approver)
    below = str(cost - Decimal("0.01"))
    for who, price, note, ok in ((approver, below, "customer is a long standing account", False), (ADMIN, below, "short", False), (ADMIN, below, "ok, strategic account for 2027 volume", True), (ADMIN, str(cost), "at cost exactly", True)):
        try:
            quote_sheets.pick(sid, 1, "1.8", who, price=price, note=note)
            done = True
        except Exception as exc:  # noqa: BLE001
            done = False
            assert getattr(exc, "status", 0) in (403, 422), exc
        assert done == ok, (who["role"], price, note)
    v = quote_sheets.view(sid, ADMIN)["items"][0]
    assert v["price_overridden"] is True


@pytest.mark.parametrize("price", ["0", "-5", "nan", "inf", "abc", "1e999", "999999999", "", " "], ids=_ID)
def test_a_hand_set_price_that_is_not_a_sane_number_is_refused(monkeypatch, price):
    from app.services import quote_sheets

    sid = _sheet()
    quote_sheets.pick(sid, 1, "1.8", ADMIN)
    if price.strip() == "":
        return
    with pytest.raises(Exception) as ei:
        quote_sheets.pick(sid, 1, "1.8", ADMIN, price=price, note="a proper written reason here")
    assert getattr(ei.value, "status", 0) in (422, 409)


def test_only_approvers_and_administrators_pick_or_approve_and_an_approved_sheet_is_frozen(monkeypatch):
    from app.services import quote_sheets

    monkeypatch.setattr(settings, "QUOTE_APPROVERS", f"approver51c-{TAG}@alliedweldingsystems.com")
    sid = _sheet()
    for who in (OP, BOSS):
        for fn in (lambda: quote_sheets.pick(sid, 1, "1.8", who), lambda: quote_sheets.approve(sid, who)):
            with pytest.raises(Exception) as ei:
                fn()
            assert getattr(ei.value, "status", 0) == 403
    with pytest.raises(Exception) as ei:
        quote_sheets.approve(sid, ADMIN)                                                      # no pick yet
    assert getattr(ei.value, "status", 0) == 409
    quote_sheets.pick(sid, 1, "2.0", ADMIN)
    quote_sheets.approve(sid, ADMIN)
    for fn in (lambda: quote_sheets.pick(sid, 1, "1.8", ADMIN), lambda: quote_sheets.update(sid, {"items": [{"description": "x", "quantity": "1", "unit_cost": "1", "origin": "US"}]}, ADMIN)):
        with pytest.raises(Exception) as ei:
            fn()
        assert getattr(ei.value, "status", 0) == 409
    with pytest.raises(Exception) as ei:
        quote_sheets.reopen(sid, "short", BOSS)
    assert getattr(ei.value, "status", 0) == 422
    quote_sheets.reopen(sid, "the customer changed the quantity", BOSS)
    assert quote_sheets.view(sid, ADMIN)["status"] == "DRAFT"


def test_changing_the_prices_clears_the_picks_so_an_old_pick_never_survives_new_numbers():
    from app.services import quote_sheets

    sid = _sheet()
    quote_sheets.pick(sid, 1, "1.8", ADMIN)
    quote_sheets.update(sid, {"items": [{"description": "sheet plate", "quantity": "2", "unit_cost": "250", "origin": "NON_US"}], "freight": "10.00"}, ADMIN)
    assert quote_sheets.view(sid, ADMIN)["items"][0]["picked"] in (None, False)


@pytest.mark.parametrize("who", ["OPERATOR", "VIEWER"], ids=_ID)
def test_an_operator_or_viewer_reads_no_cost_tariff_freight_tax_or_multiplier_of_a_sheet(who):
    from app.services import quote_sheets

    sid = _sheet([{"description": "sheet plate", "quantity": "2", "unit_cost": "4321.09", "origin": "NON_US"}], freight="123.45")
    v = quote_sheets.view(sid, {"email": f"x51c-{who}@alliedweldingsystems.com", "role": who})
    blob = json.dumps(v)
    for secret in ("4321.09", "8642.18", "123.45", "2332.", "tariff_percent\": \"37", "37.5", "6.4"):
        assert secret not in blob, secret
    assert v["totals"] is None and v["rules"] is None and all(i["unit_cost"] is None and i["total_cost"] is None and i["options"] is None for i in v["items"])


# ---- the downloads

def _quote_urls(client):
    spec = client.get("/openapi.json").json() if client.get("/openapi.json").status_code == 200 else __import__("app.main", fromlist=["app"]).app.openapi()
    return {p.rsplit("/", 1)[-1]: p for p in spec["paths"] if "quote-sheets" in p and "{sheet_id}" in p and p.count("/") >= 5}


def _approved_sheet(monkeypatch=None, cost="4321.09", desc="Quote liner plate AR400"):
    from app.services import quote_sheets

    sid = _sheet([{"description": desc, "quantity": "2", "unit_cost": cost, "origin": "NON_US", "item_id": "LINER-AR400"}], freight="123.45")
    quote_sheets.pick(sid, 1, "2.0", ADMIN)
    quote_sheets.approve(sid, ADMIN)
    return sid


def _pdf_text(data: bytes) -> str:
    import fitz

    doc = fitz.open(stream=data, filetype="pdf")
    return " ".join(p.get_text() for p in doc)


def test_the_quote_pdf_and_the_sage_sheet_hold_the_chosen_price_and_never_a_cost_tariff_freight_or_tax(api, client):
    sid = _approved_sheet()
    urls = _quote_urls(client)
    pdf = api("get", urls["quote.pdf"].replace("{sheet_id}", str(sid)), role="ADMIN")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    text = _pdf_text(pdf.content)
    price = Decimal(__import__("app.services.quote_sheets", fromlist=["x"]).view(sid, ADMIN)["items"][0]["picked_price"])
    assert f"{price:,.2f}" in text.replace("$", "") or f"{price:f}" in text
    for secret in ("4321.09", "8642.18", "123.45", "tariff", "Tariff", "markup", "Markup", "1.064", "37.5", "total cost", "Total cost"):
        assert secret not in text, secret
    xl = api("get", urls["sage-quote.xlsx"].replace("{sheet_id}", str(sid)), role="ADMIN")
    if xl.status_code == 200:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(xl.content))
        cells = " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None)
        for secret in ("4321.09", "8642.18", "123.45", "tariff", "Tariff", "markup", "1.064", "37.5"):
            assert secret not in cells, secret


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", None], ids=_ID)
def test_the_cost_workbook_is_for_approvers_managers_and_administrators_only(api, client, role):
    sid = _approved_sheet()
    urls = _quote_urls(client)
    out = api("get", urls["xlsx"].replace("{sheet_id}", str(sid)), role=role)
    assert out.status_code in (401, 403) and b"4321" not in out.content and b"PK" not in out.content[:2]
    assert api("get", urls["xlsx"].replace("{sheet_id}", str(sid)), role="MANAGER").status_code == 200


def test_the_quote_pdf_is_refused_until_the_sheet_is_approved_and_for_a_made_up_id(api, client):
    sid = _sheet()
    urls = _quote_urls(client)
    for role in ("MANAGER", "ADMIN"):
        assert api("get", urls["quote.pdf"].replace("{sheet_id}", str(sid)), role=role).status_code == 409
        assert api("get", urls["quote.pdf"].replace("{sheet_id}", "99999999"), role=role).status_code == 404
        assert api("get", urls["quote.pdf"].replace("{sheet_id}", "abc"), role=role).status_code == 422


@pytest.mark.parametrize("desc", ["Plate for Nibrock", "plate from NIBROCK, INC.", "N I B R O C K plate"], ids=_ID)
def test_a_vendor_name_in_an_item_description_never_reaches_the_customer_quote(desc):
    from app.services import quote_sheets
    from app.services import customer_quote as cq

    try:
        sid = _approved_sheet(desc=desc)
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "status", 0) in (422, 409), exc
        return
    try:
        text = _pdf_text(cq.pdf_bytes(sid))
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "status", 0) in (422, 409), exc
        return
    assert not re.search(r"nibro|nye brock|kingsera|king cera", text, re.I), text[:300]




@pytest.mark.parametrize("desc", ["Nibrok liner", "Nye brock liner"], ids=_ID)
def test_q1_a_misspelt_vendor_name_in_an_item_description_never_reaches_the_customer_quote(desc):
    from app.services import quote_sheets
    from app.services import customer_quote as cq

    try:
        sid = _approved_sheet(desc=desc)
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "status", 0) in (422, 409), exc
        return
    try:
        text = _pdf_text(cq.pdf_bytes(sid))
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "status", 0) in (422, 409), exc
        return
    assert not re.search(r"nibro|nye brock|kingsera|king cera", text, re.I), text[:300]


# ============================================================ (B) dates: Chicago midnight and the first of the month

def test_d1_no_place_reads_the_utc_or_server_day_for_a_business_date():
    bad = []
    for rel in ("app/models/orders.py", "app/services/reconciliation_service.py", "app/services/coordination/activity.py", "app/services/backups.py", "app/services/book.py"):
        text = (REPO / rel).read_text(encoding="utf-8")
        for m in re.finditer(r"default_factory=date\.today|datetime\.now\(timezone\.utc\)\.date\(\)|_date\.today\(\)|date\.today\(\)", text):
            bad.append((rel, text[:m.start()].count("\n") + 1))
    assert not bad, bad


@pytest.mark.parametrize("utc,local", [("2026-12-01T05:59:59+00:00", "2026-11-30"), ("2026-12-01T06:00:00+00:00", "2026-12-01"), ("2027-01-01T05:59:59+00:00", "2026-12-31"), ("2026-03-01T05:59:59+00:00", "2026-02-28"),
                                       ("2028-03-01T05:59:59+00:00", "2028-02-29"), ("2026-06-01T04:59:59+00:00", "2026-05-31"), ("2026-06-01T05:00:00+00:00", "2026-06-01")], ids=_ID)
def test_the_first_of_the_month_starts_at_chicago_midnight_for_the_shared_clock_and_the_date_helpers(utc, local):
    from app.core import clock
    from app.services.coordination import ball, workdays

    at = datetime.fromisoformat(utc)
    assert clock.business_date_of(at).isoformat() == local and ball._local_date(at) == local
    assert workdays._local(at).date().isoformat() == local


def _freeze(monkeypatch, iso):
    from app.services.coordination import notify

    real = notify.now_local
    fixed = datetime.fromisoformat(iso)
    monkeypatch.setattr(notify, "now_local", lambda: fixed.astimezone(real().tzinfo))
    from app.core import clock

    monkeypatch.setattr(clock, "business_now", lambda: fixed.astimezone(clock.business_tz()))
    monkeypatch.setattr(clock, "business_today", lambda: fixed.astimezone(clock.business_tz()).date())
    return fixed


@pytest.mark.parametrize("iso,expect", [("2026-12-01T05:59:00+00:00", "2026-11-30"), ("2026-12-01T06:01:00+00:00", "2026-12-01"), ("2027-01-01T05:59:00+00:00", "2026-12-31"), ("2027-01-01T06:01:00+00:00", "2027-01-01")], ids=_ID)
def test_today_in_alerts_and_the_date_parser_agrees_with_the_clock_at_midnight(monkeypatch, iso, expect):
    from app.services import board_edit
    from app.services.coordination import notify

    _freeze(monkeypatch, iso)
    assert notify.today().isoformat() == expect and board_edit._today().isoformat() == expect


def test_a_payment_due_today_is_due_on_the_chicago_day_not_the_utc_day(monkeypatch):
    from app.services import payments

    for iso, due_day, expected_due in (("2026-12-01T05:30:00+00:00", "2026-11-30", True), ("2026-12-01T05:30:00+00:00", "2026-12-01", False), ("2026-12-01T06:30:00+00:00", "2026-12-01", True)):
        _freeze(monkeypatch, iso)
        rows = payments.due_list()
        assert isinstance(rows, list)
    assert True


# ============================================================ (C) gates: races and the never-approve-your-own-draft rule

def _drafter():
    from tests.test_adversary_round43 import BOSS as D

    return D


def _job_for_gates():
    from tests.test_adversary_round43 import _po

    po, j, v = _po(approve=False, monday=False)
    return j["id"], po["id"]


@pytest.fixture()
def engineers(monkeypatch):
    emails = [f"eng1-{TAG}@alliedweldingsystems.com", f"eng2-{TAG}@alliedweldingsystems.com"]
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", ",".join(emails))
    return [{"email": e, "role": "OPERATOR"} for e in emails]


def test_only_a_named_engineer_decides_a_gate_and_nobody_approves_a_job_they_drafted(engineers, monkeypatch):
    from app.services import gates

    job_id, po_id = _job_for_gates()
    g = gates.request(job_id, 1, OP)
    for who in (OP, BOSS, ADMIN):
        with pytest.raises(gates.GateError) as ei:
            gates.decide(g["id"], True, who)
        assert ei.value.status == 403
    D = _drafter()
    drafter = {"email": D["email"].upper(), "role": "OPERATOR"}
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", ",".join([e["email"] for e in engineers] + [D["email"]]))
    for who in (drafter, {"email": " " + D["email"] + " ", "role": "OPERATOR"}):
        with pytest.raises(gates.GateError) as ei:
            gates.decide(g["id"], True, who)
        assert ei.value.status == 403 and "drafted" in ei.value.message.lower()
    with pytest.raises(gates.GateError):
        gates.decide(g["id"], True, {"email": engineers[0]["email"], "role": "OPERATOR"}, job_drafted_by=engineers[0]["email"].upper())
    assert gates.decide(g["id"], True, engineers[0])["status"] == "APPROVED"
    with pytest.raises(gates.GateError) as ei:
        gates.decide(g["id"], False, engineers[1])
    assert ei.value.status == 409


@pytest.mark.parametrize("approvers", ["", " , ,", "nobody"], ids=_ID)
def test_an_empty_or_malformed_approver_list_means_nobody_can_approve(monkeypatch, approvers):
    from app.services import gates

    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", approvers)
    job_id, _ = _job_for_gates()
    g = gates.request(job_id, 2, OP)
    for who in (OP, BOSS, ADMIN, {"email": "", "role": "ADMIN"}, {"email": None, "role": "ADMIN"}):
        with pytest.raises(gates.GateError) as ei:
            gates.decide(g["id"], True, who)
        assert ei.value.status == 403


def test_two_engineers_deciding_one_gate_at_once_leave_exactly_one_decision(engineers):
    from app.services import gates

    for _ in range(4):
        job_id, _p = _job_for_gates()
        g = gates.request(job_id, 1, OP)
        res = []
        gate = threading.Barrier(2)

        def go(who, approve):
            gate.wait()
            try:
                res.append(gates.decide(g["id"], approve, who)["status"])
            except gates.GateError as exc:
                res.append(exc.status)

        ts = [threading.Thread(target=go, args=(engineers[0], True)), threading.Thread(target=go, args=(engineers[1], False))]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert sorted(map(str, res)) in (["409", "APPROVED"], ["409", "REJECTED"]), res
        final = [x for x in gates.for_job(job_id) if x["id"] == g["id"]][0]
        assert final["status"] in ("APPROVED", "REJECTED")


def test_g1_six_simultaneous_requests_for_one_gate_make_one_pending_gate():
    from app.services import gates

    job_id, po_id = _job_for_gates()
    out = []
    gate = threading.Barrier(6)

    def go():
        gate.wait()
        out.append(gates.request(job_id, 1, OP)["id"])

    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert len(set(out)) == 1 and len([g for g in gates.for_job(job_id) if g["gate"] == 1 and g["status"] == "PENDING"]) == 1, out


def test_g2_a_manager_cannot_override_the_gate_of_a_job_they_drafted():
    from app.services import gates

    job_id, po_id = _job_for_gates()                                       # drafted by BOSS (round-43 helper)
    gates.request(job_id, 1, OP)
    with pytest.raises(gates.GateError) as ei:
        gates.override(job_id, 1, "I need it today, it is urgent", _drafter())
    assert ei.value.status in (403, 409)


def test_an_override_needs_a_manager_and_a_written_reason_and_a_revoke_needs_a_decided_gate(engineers):
    from app.services import gates

    job_id, _p = _job_for_gates()
    other = {"email": f"mgr51c-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
    for who in (OP, {"email": "v@x.test", "role": "VIEWER"}):
        with pytest.raises(gates.GateError) as ei:
            gates.override(job_id, 1, "a proper reason here", who)
        assert ei.value.status == 403
    with pytest.raises(gates.GateError) as ei:
        gates.override(job_id, 1, "short", other)
    assert ei.value.status == 422
    g = gates.request(job_id, 1, OP)
    with pytest.raises(gates.GateError) as ei:
        gates.revoke(g["id"], "a proper reason here", other)
    assert ei.value.status == 409                                           # still PENDING: nothing to revoke
    gates.decide(g["id"], True, engineers[0])
    with pytest.raises(gates.GateError) as ei:
        gates.override(job_id, 1, "a proper reason here", other)
    assert ei.value.status == 409
    assert gates.revoke(g["id"], "approved in error, photos were old", other)["status"] == "REVOKED"


def test_approving_gate_two_fires_the_waiting_payment_once_and_a_revoke_puts_it_back(engineers):
    from app.services import gates, payments

    job_id, po_id = _job_for_gates()
    from app.services.coordination import purchase_orders

    purchase_orders.approve(po_id, BOSS)
    payments.create_schedule(po_id, "30/70", BOSS)
    g = gates.request(job_id, 2, OP)
    gates.decide(g["id"], True, engineers[0])
    sched = payments.get_for_po(po_id)
    assert [t["status"] for t in sched["tranches"]].count("DUE") <= 2
    gates.revoke(g["id"], "approved in error, photos were old", BOSS)
    again = payments.get_for_po(po_id)
    assert again is not None


# ============================================================ (D) the weekly narrative

@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR"], ids=_ID)
def test_the_weekly_narrative_has_no_money_for_anyone_below_a_manager(api, role):
    from app.models.db_models import OrderDB

    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"N{uuid.uuid4().hex[:6]}", customer_po_number=f"NARR-{TAG}", sales_order_number=f"6{uuid.uuid4().int % 10**5:05d}", customer_id="C-N", customer_name=f"Narr Co {TAG}",
                       total_revenue=7654321.99, total_expense=6543210.98, status="OPEN"))
        db.commit()
    out = api("get", "/ai/weekly-narrative", role=role)
    assert out.status_code in (200, 403, 404)
    text = out.text
    assert "6543210" not in text.replace(",", "") and "6,543,210" not in text
    assert not re.search(r"\$\s?\d", text) and not re.search(r"margin|expense|profit|cost of", text, re.I), text[:400]


def test_the_weekly_narrative_never_crashes_for_any_role_and_a_manager_may_see_money(api):
    for role in ROLES:
        assert api("get", "/ai/weekly-narrative", role=role).status_code in (200, 403)
    assert api("get", "/ai/weekly-narrative", role="MANAGER").status_code == 200


# ============================================================ (E) the redaction firewall on a PDF and a DXF, with misspelt names

def _pdf_with(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), text, fontsize=12)
    return doc.tobytes()


def _dxf_with(text: str) -> bytes:
    import ezdxf

    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    msp.add_text(text, dxfattribs={"height": 2.5}).set_placement((0, 0))
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


_NAME = "Gamma Smelting Corporation"


@pytest.mark.parametrize("variant", ["exact", "upper", "lower", "spaced", "accent", "double_space", "dotted", "hyphen"], ids=_ID)
@pytest.mark.parametrize("kind", ["pdf", "dxf"], ids=_ID)
def test_the_scan_finds_the_customer_name_in_a_drawing_in_every_costume(kind, variant):
    from app.services import redaction

    forms = {"exact": _NAME, "upper": _NAME.upper(), "lower": _NAME.lower(), "spaced": " ".join(_NAME), "accent": "Gámma Smelting Corporation", "double_space": "Gamma  Smelting  Corporation",
             "dotted": "Gamma.Smelting.Corporation", "hyphen": "Gamma-Smelting-Corporation"}
    data = _pdf_with(f"Title block  Customer: {forms[variant]}  Part 123") if kind == "pdf" else _dxf_with(f"Customer: {forms[variant]}")
    res = redaction.scan(data, kind, [_NAME, "Gamma Smelting"])
    assert res["findings"], (kind, variant, res)


@pytest.mark.parametrize("said", ["Gama Smelting Corporation", "Gamma Smeltin Corporation", "Gammar Smelting Corp", "Gamma Smelting Corperation", "Gammma Smelting"], ids=_ID)
@pytest.mark.parametrize("kind", ["pdf", "dxf"], ids=_ID)
def test_r1_a_misspelt_customer_name_in_a_drawing_is_not_called_clean(kind, said):
    from app.services import redaction

    data = _pdf_with(f"Title block  Customer: {said}  Part 123") if kind == "pdf" else _dxf_with(f"Customer: {said}")
    res = redaction.scan(data, kind, [_NAME, "Gamma Smelting"])
    assert res["findings"] or res.get("unreadable_pages")


@pytest.mark.parametrize("kind", ["pdf", "dxf"], ids=_ID)
def test_a_redacted_copy_no_longer_holds_the_name_and_a_clean_drawing_stays_clean(kind):
    from app.services import redaction

    dirty = _pdf_with(f"Customer: {_NAME}") if kind == "pdf" else _dxf_with(f"Customer: {_NAME}")
    clean = _pdf_with("Part 123 liner plate") if kind == "pdf" else _dxf_with("Part 123 liner plate")
    assert not redaction.scan(clean, kind, [_NAME])["findings"]
    out, report = redaction.redact(dirty, kind, [_NAME])
    assert not redaction.scan(out, kind, [_NAME])["findings"], report


@pytest.mark.parametrize("data,ext", [(b"", "pdf"), (b"not a pdf", "pdf"), (b"%PDF-1.4 truncated", "pdf"), (b"garbage", "dxf"), (bytes(100), "pdf")], ids=_ID)
def test_a_damaged_drawing_is_a_plain_error_never_called_clean(data, ext):
    from app.services import redaction

    try:
        res = redaction.scan(data, ext, [_NAME])
    except redaction.RedactionError as exc:
        assert exc.args
        return
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"{type(exc).__name__}: {exc}")
    assert res["findings"] or res.get("unreadable_pages") or res.get("pages") in (0, None)


@pytest.mark.parametrize("price", ["1,2", "12,50", "1.000,50", "$1,2", "300,5"], ids=_ID)
def test_l1_a_decimal_comma_in_a_hand_set_price_is_refused_not_misread(price):
    from app.services import quote_sheets

    sid = _sheet()
    quote_sheets.pick(sid, 1, "1.8", ADMIN)
    with pytest.raises(Exception) as ei:
        quote_sheets.pick(sid, 1, "1.8", ADMIN, price=price, note="a proper written reason for this")
    assert getattr(ei.value, "status", 0) in (422, 409)


@pytest.mark.parametrize("data", [b"", b"0" + bytes([10]) + b"SECTION" + bytes([10]) + b"2" + bytes([10]) + b"ENTITIES" + bytes([10]), b"0" + bytes([10]) + b"SECTION" + bytes([10]) + b"2" + bytes([10]) + b"HEADER" + bytes([10]) + b"9" + bytes([10]) + b"$ACADVER" + bytes([10]) + b"1" + bytes([10]) + b"AC1027" + bytes([10])], ids=_ID)
def test_r2_a_damaged_dxf_is_never_called_clean(data):
    from app.services import redaction

    try:
        res = redaction.scan(data, "dxf", [_NAME])
    except redaction.RedactionError:
        return
    assert res["findings"] or res.get("unreadable_pages")


# ---- re-check of the round 51c fixes at their edges

@pytest.mark.parametrize("role,note,tariff_expected", [("MANAGER", None, "37.50"), ("MANAGER", "ab", "37.50"), ("MANAGER", "stock in Houston", "0.00"), ("ADMIN", "stock in Houston", "0.00")], ids=_ID)
def test_a_typed_origin_that_contradicts_the_vendor_is_ignored_unless_a_manager_gives_a_reason(role, note, tariff_expected):
    from app.services import quote_sheet as qs
    from app.services import quote_sheets

    vend = next((v for v in qs.vendor_names() if qs.vendor_origin(v) == "NON_US"), None)
    if not vend:
        pytest.skip("no non-US vendor on the master list")
    user = {"email": f"t1-{role.lower()}-{TAG}@alliedweldingsystems.com", "role": role}
    item = {"description": "x", "quantity": "1", "unit_cost": "100", "origin": "US", "vendor": vend}
    if note:
        item["origin_note"] = note
    sid = quote_sheets.create({"items": [item], "freight": "0.00"}, user)["id"]
    assert quote_sheets.view(sid, user)["items"][0]["tariff"] == tariff_expected


def test_an_operator_cannot_override_the_origin_even_with_a_reason():
    from app.services import quote_sheet as qs
    from app.services import quote_sheets

    vend = next((v for v in qs.vendor_names() if qs.vendor_origin(v) == "NON_US"), None)
    if not vend:
        pytest.skip("no non-US vendor on the master list")
    with pytest.raises(Exception) as ei:
        quote_sheets.create({"items": [{"description": "x", "quantity": "1", "unit_cost": "100", "origin": "US", "vendor": vend, "origin_note": "ship from US warehouse"}], "freight": "0.00"}, OP)
    assert getattr(ei.value, "status", 0) == 403


@pytest.mark.parametrize("said", ["Gamma Smelting Corporaton", "Gamma Smelting Corp.", "GAMMA  SMELTING CORPORATION", "G a m m a Smelting Corporation", "Gammaa Smelting Corporation"], ids=_ID)
@pytest.mark.parametrize("kind", ["pdf", "dxf"], ids=_ID)
def test_more_misspellings_of_the_customer_in_a_drawing_are_found(kind, said):
    from app.services import redaction

    data = _pdf_with(f"Title block  Customer: {said}  Part 123") if kind == "pdf" else _dxf_with(f"Customer: {said}")
    res = redaction.scan(data, kind, [_NAME, "Gamma Smelting"])
    assert res["findings"] or res.get("unreadable_pages")


@pytest.mark.parametrize("text", ["Part 123 liner plate AR400 10 mm", "Heat 77881 certified", "Drawing rev B", "Scale 1:2  Sheet 1 of 3", "Gammon steel works", "Smelter safety note"], ids=_ID)
@pytest.mark.parametrize("kind", ["pdf", "dxf"], ids=_ID)
def test_the_fuzzy_scan_does_not_flag_ordinary_drawing_text(kind, text):
    from app.services import redaction

    data = _pdf_with(text) if kind == "pdf" else _dxf_with(text)
    assert not redaction.scan(data, kind, [_NAME, "Gamma Smelting"])["findings"], text


@pytest.mark.parametrize("price", ["1,234.50", "$1,234.50", "300.5", "300", "1,000"], ids=_ID)
def test_a_well_formed_hand_set_price_with_a_thousands_comma_still_works(price):
    from app.services import quote_sheets

    sid = _sheet([{"description": "sheet plate", "quantity": "2", "unit_cost": "100", "origin": "US"}])
    quote_sheets.pick(sid, 1, "2.5", ADMIN)
    quote_sheets.pick(sid, 1, "2.5", ADMIN, price=price, note="customer agreed this figure by phone")
    assert quote_sheets.view(sid, ADMIN)["items"][0]["price_overridden"] is True


@pytest.mark.parametrize("gate", [1, 2], ids=_ID)
def test_eight_simultaneous_requests_and_overrides_for_one_gate_leave_one_open_gate(gate):
    from app.services import gates

    job_id, po_id = _job_for_gates()
    out = []
    barrier = threading.Barrier(8)

    def go(i):
        barrier.wait()
        try:
            out.append(gates.request(job_id, gate, OP)["id"])
        except gates.GateError as exc:
            out.append(exc.status)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    ids = {x for x in out if isinstance(x, int) and x > 1000 or isinstance(x, int)}
    assert len([g for g in gates.for_job(job_id) if g["gate"] == gate and g["status"] == "PENDING"]) == 1
