"""Round 36 (adversary): the customer quote (quote.pdf, email draft, Sage paste sheet and Sage quote CSV), the forwarder handoff draft, and the quote text readers (read-vendor-quote / read-freight). Temp DB
and files only; reportlab/openpyxl read back; AI and network are fakes; nothing is sent or written to Sage/monday. xfail(strict=False, reason="ADV36-Tn ...") marks holes."""
import io
import time
import uuid
from datetime import date, timedelta

import fitz
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import customer_quote, quote_inputs, quote_sheets
from app.services.coordination import jobs, purchase_orders, rfqs
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
ADMIN = {"email": f"admin36-{TAG}@alliedweldingsystems.com", "role": "ADMIN"}
BOSS = {"email": f"boss36-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
OTHER_BOSS = {"email": "other-" + BOSS["email"], "role": "MANAGER"}                          # a manager who did not draft the job: nobody overrides a gate on a job they drafted
OPER = {"email": f"op36-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = f"Quillon Mills {TAG}"
VENDOR = f"Nibrock{TAG} Fabrication"
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a36-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    return call


def _sheet(description="Flex hose 5in x 120in", note="", origin="US", approve=True, vendor=VENDOR, rfq=True):
    r = rfqs.create({"customer": CUSTOMER, "contact_email": f"buyer{uuid.uuid4().hex[:4]}@quillon-example.test", "subject": f"q36 {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    s = quote_sheets.create({"items": [{"description": description, "quantity": "2", "unit_cost": "100", "vendor": vendor, "origin": origin, "weight": "10", "item_id": "PIPE"}], "freight": "20", "rfq_id": r["id"], "note": note}, ADMIN)
    sid = s["id"]
    if approve:
        v = quote_sheets.view(sid, ADMIN)
        opts = v["items"][0]["options"]
        quote_sheets.pick(sid, 1, opts[0]["multiplier"], ADMIN)
        quote_sheets.approve(sid, ADMIN)
    return sid, r


def _pdf_text(data):
    d = fitz.open(stream=data, filetype="pdf")
    return "\n".join(p.get_text() for p in d), d.metadata


# =============================================================== (1) customer quote PDF and email draft

def test_the_pdf_needs_an_approved_sheet_and_shows_no_vendor_cost_or_multiplier():
    sid, r = _sheet(approve=False)
    with pytest.raises(customer_quote.QuoteError) as e:
        customer_quote.pdf_bytes(sid)
    assert e.value.status == 409
    sid, r = _sheet()
    text, meta = _pdf_text(customer_quote.pdf_bytes(sid))
    low = text.lower()
    assert "quotation" in low and CUSTOMER.lower() in low and "inland freight" in low
    assert VENDOR.lower() not in low and "nibrock" not in low and "tariff" not in low and "multiplier" not in low and "unit cost" not in low
    assert "100.00" not in text.replace("1,", "1")  # the raw vendor cost is not printed as a price
    assert not any(v for k, v in meta.items() if k in ("author", "subject", "keywords", "creator") and str(v).lower() not in ("", "(anonymous)", "anonymous", "none", "(unspecified)", "unspecified"))


@pytest.mark.parametrize("desc", [f"Flex hose, made by {VENDOR} in Shenzhen", "Flex hose (ex-works China, factory cost $100.00)", f"Flex hose SKU NB-1234 from {VENDOR.upper()}", f"Flex hose ​{VENDOR.split()[0]}​"], ids=range(4))
def test_q1_a_vendor_name_origin_or_cost_in_a_description_never_reaches_the_customer_pdf(desc):
    try:
        sid, r = _sheet(description=desc)                                      # refused when the sheet is made: a vendor name or a cost never gets as far as a quote
        data = customer_quote.pdf_bytes(sid)
    except (customer_quote.QuoteError, quote_sheets.QuoteError):
        return
    low = _pdf_text(data)[0].lower()
    assert "nibrock" not in low and "china" not in low and "shenzhen" not in low and "factory cost" not in low


def test_q2_the_quote_date_and_validity_are_frozen_at_approval(monkeypatch):
    from app.services.coordination import notify

    sid, r = _sheet()
    first = customer_quote.build(sid)
    later = date.today() + timedelta(days=45)
    monkeypatch.setattr(notify, "today", lambda *a, **k: later)
    again = customer_quote.build(sid)
    assert (first["date"], first["valid_until"]) == (again["date"], again["valid_until"])


def test_the_email_draft_is_a_draft_to_a_plain_address_and_never_sent(api):
    sid, r = _sheet()
    for bad in ("", "a", "a@b", "a b@c.com", "a@b.com,c@d.com", "<a@b.com>", "a@b.com\nBcc: x@y.test"):
        if bad == "":
            continue
        out = api("post", f"/quote-sheets/{sid}/email-draft", role="OPERATOR", json={"to": bad})
        assert out.status_code == 422, bad
    ok = api("post", f"/quote-sheets/{sid}/email-draft", role="OPERATOR", json={})
    assert ok.status_code == 200 and ok.json()["drafted"] is True and "Nothing was sent" in ok.json()["message"]
    unapproved, _r = _sheet(approve=False)
    assert api("post", f"/quote-sheets/{unapproved}/email-draft", role="OPERATOR", json={}).status_code == 409


def test_the_quote_routes_are_staff_only_and_a_view_only_sign_in_gets_nothing(api):
    sid, r = _sheet()
    for path in (f"/quote-sheets/{sid}", f"/quote-sheets/{sid}/quote.pdf", f"/quote-sheets/{sid}/sage-quote", f"/quote-sheets/{sid}/sage-quote.xlsx", f"/quote-sheets/{sid}/xlsx"):
        assert api("get", path, role=None).status_code in (401, 403)
        assert api("get", path, role="VIEWER").status_code == 403


def test_cost_tariff_and_freight_are_null_for_an_operator_who_is_not_an_approver(api):
    sid, r = _sheet()
    op = api("get", f"/quote-sheets/{sid}", role="OPERATOR").json()
    text = str(op)
    assert "unit_cost" not in text or op["items"][0].get("unit_cost") in (None, "")
    assert api("get", f"/quote-sheets/{sid}/xlsx", role="OPERATOR").status_code in (403, 200) and api("get", f"/quote-sheets/{sid}/xlsx", role="OPERATOR").status_code == 403
    assert api("post", f"/quote-sheets/{sid}/approve", role="OPERATOR").status_code == 403
    assert api("post", f"/quote-sheets/{sid}/pick", role="OPERATOR", json={"item": 1, "multiplier": "1.5"}).status_code == 403
    assert api("post", f"/quote-sheets/{sid}/reopen", role="OPERATOR", json={"reason": "wanted to change it"}).status_code == 403


def test_a_reopened_sheet_stops_making_a_pdf_until_approved_again():
    sid, r = _sheet()
    quote_sheets.reopen(sid, "the vendor changed the price", BOSS)
    with pytest.raises(customer_quote.QuoteError) as e:
        customer_quote.pdf_bytes(sid)
    assert e.value.status == 409


# =============================================================== (2) forwarder handoff draft

def _po_for_handoff(vendor_email=True):
    r = rfqs.create({"customer": CUSTOMER, "subject": f"h36 {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], VENDOR, BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 4321.09}])
    purchase_orders.update(po["id"], {"vendor_email": f"s{uuid.uuid4().hex[:5]}@vendor-example.test"}, BOSS)
    po = purchase_orders.approve(po["id"], BOSS)
    return po, j


def _handoff(api, po_id, role="OPERATOR", **kw):
    body = {"po_id": po_id, "forwarder_email": "fwd@forwarder-example.test", "note": ""}
    body.update(kw)
    return api("post", "/shipments/forwarder-handoff-draft", role=role, json=body)


def test_handoff_is_refused_until_gate_2_has_passed_and_a_manager_override_with_a_reason_counts_and_is_audited(api, monkeypatch):
    from app.core.database import SessionLocal
    from app.models.db_models import AuditLogDB
    from app.services import gates

    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", f"eng36-{TAG}@alliedweldingsystems.com")
    po, j = _po_for_handoff()
    assert _handoff(api, po["id"], role=None).status_code in (401, 403)
    assert _handoff(api, po["id"], role="VIEWER").status_code == 403
    blocked = _handoff(api, po["id"])
    assert blocked.status_code == 409 and isinstance(blocked.json()["detail"], str)
    with pytest.raises(Exception):
        gates.override(j["id"], 2, "operator tries to pass the gate", OPER)
    gates.override(j["id"], 2, "photos approved by phone, Athish confirmed", OTHER_BOSS)
    ok = _handoff(api, po["id"])
    assert ok.status_code == 200 and ok.json()["drafted"] is True
    with SessionLocal() as db:
        acts = {a.action for a in db.query(AuditLogDB).all()}
    assert "FORWARDER_HANDOFF_DRAFTED" in acts and any("OVERRID" in a for a in acts)


def test_handoff_draft_never_names_the_customer_or_carries_prices_and_checks_the_note(api, monkeypatch):
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB
    from app.services import gates

    po, j = _po_for_handoff()
    gates.override(j["id"], 2, "photos approved by phone, Athish confirmed", OTHER_BOSS)
    ok = _handoff(api, po["id"], note="Please call Maria on arrival")
    assert ok.status_code == 200
    with SessionLocal() as db:
        args = dict(db.get(AssistantActionDB, ok.json()["action_id"]).args or {})
    low = (args["body"] + args["subject"]).lower()
    assert CUSTOMER.lower() not in low and "quillon" not in low and "4321" not in low and "$" not in low and args["_audience"] == "forwarder"
    for note in (f"for {CUSTOMER}", CUSTOMER.upper(), "Q u i l l o n  Mills", "c/o Quillon-Mills"):
        out = _handoff(api, po["id"], note=note)
        assert out.status_code == 422, note
    for bad in ("", "a", "a@b", "<a@b.com>", "a@b.com;c@d.com", "a@b.com\nBcc: x@y.test"):
        assert _handoff(api, po["id"], forwarder_email=bad).status_code == 422, bad
    assert _handoff(api, 99999999).status_code == 404


def test_h1_the_handoff_note_is_checked_for_prices():
    from app.services import follow_ups, gates

    po, j = _po_for_handoff()
    gates.override(j["id"], 2, "photos approved by phone, Athish confirmed", OTHER_BOSS)
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB

    try:
        out = follow_ups.handoff_draft(po["id"], "fwd@forwarder-example.test", "The vendor invoice total is $48,000.00, we paid 50% deposit", OPER)
    except follow_ups.FollowUpError:
        return
    with SessionLocal() as db:
        body = str((db.get(AssistantActionDB, out["action_id"]).args or {}).get("body"))
    assert "48,000" not in body


# =============================================================== (3) quote text readers

HOSTILE = [lambda: "1 " + "Flex hose " * 40000, lambda: ("$1,000.00 " * 40 + "\n") * 400, lambda: "a" * 60000, lambda: ("1 x " * 100 + "\n") * 400, lambda: " " * 60000 + "5",
           lambda: "Total " + "$" * 50000, lambda: ("12345678901234567890." + "9" * 400 + "\n") * 150, lambda: "\n".join(f"{i} item {i} 1 $1.00 $1.00" for i in range(5000)), lambda: " " * 60000, lambda: "$" + "1," * 30000 + ".00"]


@pytest.mark.parametrize("make", HOSTILE, ids=range(len(HOSTILE)))
def test_the_quote_readers_are_fast_and_capped_on_hostile_text(make):
    text = make()
    t0 = time.perf_counter()
    out = quote_inputs.read_vendor_lines(text)
    fr = quote_inputs.read_freight(text)
    assert time.perf_counter() - t0 < 5 and len(out["lines"]) <= 400 and len(fr["candidates"]) <= 20


def test_the_readers_say_what_they_could_not_read_and_flag_money_and_foreign_currency():
    out = quote_inputs.read_vendor_lines("1  Flex hose 5in x 120in   2   $1,040.00   $2,080.00\n2  Gasket  1  ¥500.00  ¥500.00\nTotal $9,999.00")
    assert out["lines"] and out["lines"][0]["quantity"] == "2" and out["lines"][0]["check"]
    assert any("add up" in w for w in out["warnings"]) and any("¥" in w or "dollars" in w for w in out["warnings"])
    assert quote_inputs.read_vendor_lines("hello")["warnings"] and quote_inputs.read_vendor_lines("")["lines"] == []
    fr = quote_inputs.read_freight("Freight: $850.00\nBooking fee $25.00\nTotal: $875.00")
    assert fr["amount"] == "875.00" and fr["check"]
    two = quote_inputs.read_freight("Option A $850.00 Option B $900.00")
    assert two["amount"] is None and two["warnings"]


def test_reader_routes_are_operator_plus_and_cap_the_body(api):
    for path in ("/quote-sheets/read-vendor-quote", "/quote-sheets/read-freight"):
        assert api("post", path, role=None, json={"text": "x"}).status_code in (401, 403)
        assert api("post", path, role="VIEWER", json={"text": "x"}).status_code == 403
        assert api("post", path, role="OPERATOR", json={"text": "x" * 60001}).status_code == 422
        assert api("post", path, role="OPERATOR", json={"text": "1 item $1.00 $1.00"}).status_code == 200


SCAN_SHAPES = [lambda n: "PO" + " " * n + "!", lambda n: "Purchase Order No." + " #:" * (n // 3) + "x", lambda n: "terms " + "net " * (n // 4), lambda n: "1 " * n, lambda n: ("Item 1 qty 2 $1.00 $2.00 " * (n // 25)),
                lambda n: "a" * n, lambda n: "$" + "1," * (n // 2), lambda n: "Customer " + "x " * (n // 2) + "PO:", lambda n: "Total " + "." * n, lambda n: ("PO 123456"+chr(10))*(n // 9)]


@pytest.mark.parametrize("shape", range(len(SCAN_SHAPES)), ids=range(len(SCAN_SHAPES)))
def test_the_document_scan_text_readers_are_not_quadratic_on_hostile_text(shape):
    import sys

    from app.services import document_scanner_service as svc

    ds = sys.modules["app.services.document_scanner_service"]

    def run(n):
        t = SCAN_SHAPES[shape](n)
        t0 = time.perf_counter()
        for fn in (lambda: ds.find_po_number(t, "x.pdf"), lambda: ds.find_payment_terms(t), lambda: svc.detect_document_type(t, "x.pdf"), lambda: svc._extract_invoice_lines(t), lambda: ds.parse_quantity(t[:5000])):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        return time.perf_counter() - t0

    a, b = min(run(3000) for _ in range(3)), min(run(6000) for _ in range(3))                # best of three, so a busy machine cannot fail a growth-rate check
    assert b < 1.0 or b / max(a, 1e-3) < 3.0 or b * 100 < 5.0, f"{a:.3f}s -> {b:.3f}s (x{b / max(a, 1e-3):.1f})"


# =============================================================== (4) Sage quote paste sheet and CSV

EVIL = ['=HYPERLINK("http://evil.example/x","click")', "+SUM(1+1)", "-2+3", "@SUM(A1)", "\t=1+1"]


@pytest.mark.parametrize("evil", EVIL, ids=range(len(EVIL)))
def test_descriptions_are_text_cells_in_the_sage_paste_sheet(evil):
    from openpyxl import load_workbook

    sid, r = _sheet(description=evil + " plate")
    wb = load_workbook(io.BytesIO(customer_quote.sage_paste_xlsx(sid)))
    bad = [(c.coordinate, c.value) for ws in wb for row in ws.iter_rows() for c in row if c.data_type == "f"]
    assert not bad, bad


def test_the_sage_quote_csv_is_off_by_default_and_the_xlsx_still_works(api, monkeypatch):
    sid, r = _sheet()
    assert settings.SAGE_QUOTE_CSV_ENABLED is False
    for path in (f"/quote-sheets/{sid}/sage-quote-csv", f"/quote-sheets/{sid}/sage-quote.csv"):
        out = api("get", path, role="OPERATOR")
        assert out.status_code == 403 and "switched off" in out.json()["detail"]
    assert api("get", f"/quote-sheets/{sid}/sage-quote.xlsx", role="OPERATOR").status_code == 200
