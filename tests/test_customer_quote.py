"""The customer quote from an approved sheet: PDF, email draft and the Sage layout. The customer sees prices only: never the vendor, cost, tariff, freight, tax or multipliers. Temporary database; nothing is sent."""
import io
import re

import fitz
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services import actions
from app.services.coordination import rfqs
from tests.conftest import staff_token

APPROVER = "doug.quote@alliedweldingsystems.com"
VENDOR = "Zibo Supereal Industrial Ceramic Co. Ltd"


@pytest.fixture()
def client(auth_enforced, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "QUOTE_APPROVERS", APPROVER)
    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER", email=None):
    return {"Authorization": "Bearer " + staff_token(email or f"cq-{role.lower()}@alliedweldingsystems.com", role)}


def _approved(client, email="buyer@customer.test"):
    r = rfqs.create({"customer": "Owens Corning Insulating Systems Canada LP", "subject": "hose quote", "contact_email": email, "items": [{"description": "Flex hose", "quantity": 2}]},
                    {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    items = [{"description": "Flex hose 5in ID x 120in", "quantity": 3, "unit_cost": "500", "vendor": VENDOR, "weight": "30", "item_id": "PIPE"}, {"description": "Mounting bracket", "quantity": 3, "unit_cost": "40", "origin": "US", "weight": "10", "item_id": "FAB-WORK"}]
    sheet = client.post("/api/v1/quote-sheets", json={"items": items, "freight": "400", "rfq_id": r["id"]}, headers=H("OPERATOR")).json()
    adm = H("OPERATOR", APPROVER)
    for n, m in ((1, "2.0"), (2, "1.8")):
        assert client.post(f"/api/v1/quote-sheets/{sheet['id']}/pick", json={"item": n, "multiplier": m}, headers=adm).status_code == 200
    assert client.post(f"/api/v1/quote-sheets/{sheet['id']}/approve", headers=adm).status_code == 200
    return sheet["id"], r


def ref_of(sheet):
    """The quote number the way Sage numbers it: MMDDYYYY-n (n = that day's order of quote sheets)."""
    from datetime import datetime

    from app.services.coordination.ball import _local_date

    y, m, d = _local_date(datetime.fromisoformat(sheet["created_at"])).split("-")
    return f"{m}{d}{y}-"


def ref_of(sheet):
    """The quote number the way Sage numbers it: MMDDYYYY-n (n = that day's order of quote sheets)."""
    from datetime import datetime

    from app.services.coordination.ball import _local_date

    y, m, d = _local_date(datetime.fromisoformat(sheet["created_at"])).split("-")
    return f"{m}{d}{y}-"


def _text(pdf_bytes):
    return "".join(p.get_text() for p in fitz.open(stream=pdf_bytes, filetype="pdf"))


def test_nothing_customer_facing_exists_until_the_sheet_is_approved(client):
    sheet = client.post("/api/v1/quote-sheets", json={"items": [{"description": "x", "quantity": 1, "unit_cost": "10", "origin": "US"}], "freight": "1"}, headers=H("OPERATOR")).json()
    for path in ("quote.pdf", "sage-quote", "sage-quote.xlsx"):
        r = client.get(f"/api/v1/quote-sheets/{sheet['id']}/{path}", headers=H("OPERATOR"))
        assert r.status_code == 409 and "approved" in r.json()["detail"]
    assert client.post(f"/api/v1/quote-sheets/{sheet['id']}/email-draft", json={"to": "a@b.test"}, headers=H("OPERATOR")).status_code == 409


def test_the_pdf_shows_the_chosen_prices_terms_and_validity_and_never_the_vendor_or_any_cost(client):
    sid, r = _approved(client)
    sheet = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()
    costs = [sheet["items"][0]["total_cost"], sheet["items"][0]["tariff"], sheet["items"][0]["freight_share"], sheet["items"][0]["part_cost"], sheet["items"][1]["total_cost"]]
    pdf = client.get(f"/api/v1/quote-sheets/{sid}/quote.pdf", headers=H("OPERATOR"))
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.headers["cache-control"] == "no-store"
    text = _text(pdf.content)
    first, second = sheet["items"][0]["picked_price"], sheet["items"][1]["picked_price"]
    assert "QUOTATION" in text and "Owens Corning Insulating Systems Canada" in text and "Net 150 Days" in text and "Prices good until" in text and "inland freight" in text
    assert f"{float(first):,.2f}" in text and f"{float(second):,.2f}" in text and ref_of(sheet) in text
    for secret in ("Zibo", "Supereal", "tariff", "Tariff", "markup", "multiplier", "x2.0", "1.8", "37.5", "1.064", "margin"):
        assert secret not in text, secret
    for c in costs:
        assert f"{float(c):,.2f}" not in text, c
    total = sum(float(x) for x in (first, second))
    assert f"{total:,.2f}" in text


def test_the_email_draft_waits_for_a_person_attaches_the_quote_and_names_no_vendor(client):
    sid, r = _approved(client)
    out = client.post(f"/api/v1/quote-sheets/{sid}/email-draft", json={}, headers=H("OPERATOR")).json()
    assert out["drafted"] and out["to"] == "buyer@customer.test" and out["message"].startswith("Draft saved")
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, out["action_id"])
        assert a.status == "PENDING" and a.args["_audience"] == "customer" and a.args["_attach"][0]["type"] == "quote_pdf"
        assert "Zibo" not in a.args["body"] and "inland freight" in a.args["body"]
        files = actions.resolve_attachments(a.args["_attach"], "customer", {"email": "x@alliedweldingsystems.com", "role": "MANAGER"})
    assert files[0]["mime"] == "application/pdf" and files[0]["content"][:4] == b"%PDF"
    with pytest.raises(actions.ActionError):
        actions.resolve_attachments([{"type": "quote_pdf", "id": sid, "name": "q.pdf"}], "vendor", {"email": "x@alliedweldingsystems.com", "role": "MANAGER"})            # a vendor never gets a customer quote
    assert client.post(f"/api/v1/quote-sheets/{sid}/email-draft", json={"to": "not-an-address"}, headers=H("OPERATOR")).status_code == 422
    noaddr, _r = _approved(client, email="")
    assert client.post(f"/api/v1/quote-sheets/{noaddr}/email-draft", json={}, headers=H("OPERATOR")).status_code == 422


def test_the_sage_layout_follows_the_quote_screen_and_carries_no_cost(client):
    sid, r = _approved(client)
    rows = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()
    assert rows["header"]["customer_id"] == "10221" and rows["header"]["terms"] == "Net 150 Days" and re.fullmatch(r"\d{8}-\d+", rows["header"]["quote_reference"]) 
    assert [l["item"] for l in rows["lines"]] == [1, 2] and all(set(l) == {"item", "description", "quantity", "unit_price", "amount"} for l in rows["lines"])
    assert sum(float(l["amount"]) for l in rows["lines"]) == pytest.approx(float(rows["total"])) and "inland freight" in rows["reminder"]
    x = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote.xlsx", headers=H("OPERATOR"))
    ws = load_workbook(io.BytesIO(x.content)).active
    flat = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert x.status_code == 200 and "Customer ID" in flat and "10221" in flat and "TOTAL" in flat and "Zibo" not in flat and "tariff" not in flat.lower()


def test_a_reopened_sheet_stops_producing_a_quote(client):
    sid, r = _approved(client)
    assert client.get(f"/api/v1/quote-sheets/{sid}/quote.pdf", headers=H("OPERATOR")).status_code == 200
    assert client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "the customer changed the quantity"}, headers=H("MANAGER")).status_code == 200
    assert client.get(f"/api/v1/quote-sheets/{sid}/quote.pdf", headers=H("OPERATOR")).status_code == 409


# ---------------------------------------------------------------------------------------------------------------------- the Sage import file (off by default)
def _csv_rows(text):
    import csv as _csv

    return list(_csv.reader(io.StringIO(text)))


def _on(monkeypatch, **extra):
    monkeypatch.setattr(settings, "SAGE_QUOTE_CSV_ENABLED", True)
    for k, v in extra.items():
        monkeypatch.setattr(settings, k, v)


def test_the_sage_import_file_is_switched_off_by_default_and_needs_an_approved_sheet(client, monkeypatch):
    sid, r = _approved(client)
    assert settings.SAGE_QUOTE_CSV_ENABLED is False
    for path in ("sage-quote-csv", "sage-quote.csv"):
        off = client.get(f"/api/v1/quote-sheets/{sid}/{path}", headers=H("OPERATOR"))
        assert off.status_code == 403 and "switched off" in off.json()["detail"] and "invoice" in off.json()["detail"]
    _on(monkeypatch)
    sheet = client.post("/api/v1/quote-sheets", json={"items": [{"description": "x", "quantity": 1, "unit_cost": "10", "origin": "US", "item_id": "PIPE"}], "freight": "1"}, headers=H("OPERATOR")).json()
    assert client.get(f"/api/v1/quote-sheets/{sheet['id']}/sage-quote-csv", headers=H("OPERATOR")).status_code == 409


def test_the_file_has_the_real_69_column_header_negative_amounts_the_ar_total_and_every_row_quote_true(client, monkeypatch):
    _on(monkeypatch)
    sid, r = _approved(client)
    out = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()
    assert "SAMPLE COMPANY ONLY" in out["banner"] and out["template_is_placeholder"] is False and "shipped header" in out["template_used"] and out["file_name"].startswith("TEST-ONLY-sample-company")
    rows = _csv_rows(out["csv"])
    header, data = rows[0], rows[1:]
    assert len(header) == 69 and header[8] == "Quote" and header[9] == "Quote #" and header[10] == "Quote Good Thru Date" and all(len(row) == 69 for row in data)
    col = header.index
    assert len(data) == 2 and all(row[col("Quote")] == "TRUE" for row in data) and re.fullmatch(r"\d{8}-\d+", data[0][col("Quote #")]) and all(row[col("Invoice/CM #")] == row[col("Quote #")] for row in data)
    amounts = [float(row[col("Amount")]) for row in data]
    assert all(a < 0 for a in amounts) and all(float(row[col("Unit Price")]) > 0 and float(row[col("Quantity")]) > 0 for row in data)
    assert all(float(row[col("Accounts Receivable Amount")]) == pytest.approx(-sum(amounts)) for row in data) and all(row[col("Accounts Receivable Account")] == "<Cash Basis>" for row in data)
    assert [row[col("Invoice/CM Distribution")] for row in data] == ["1", "2"] and all(row[col("Number of Distributions")] == "2" for row in data) and [row[col("Item ID")] for row in data] == ["PIPE", "FAB-WORK"]
    assert [(row[col("G/L Account")], row[col("Tax Type")]) for row in data] == [("30000", "1"), ("30100", "2")] and data[0][col("Customer ID")] == "10221" and data[0][col("Displayed Terms")] == "Net 150 Days"
    assert data[0][col("Credit Memo")] == "FALSE" and data[0][col("Drop Ship")] == "FALSE" and data[0][col("Discount Date")] == data[0][col("Date")] and data[0][col("Invoice Note")].endswith("PRICE DOES NOT INCLUDE DELIVERY FREIGHT")
    assert re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2}", data[0][col("Date")]) and not any("Zibo" in c or "tariff" in c.lower() for row in rows for c in row) and out["csv"].count("\r\n") == 3
    from app.services import customer_quote as cq

    assert cq.lint_rows(header, data) == []
    dl = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote.csv", headers=H("OPERATOR"))
    assert dl.status_code == 200 and "TEST-ONLY" in dl.headers["content-disposition"] and "SAMPLE COMPANY" in dl.headers["x-warning"] and dl.text == out["csv"]


def test_the_lint_catches_a_lost_quote_flag_a_wrong_receivable_a_wrong_count_and_a_short_row():
    from app.services import customer_quote as cq

    header = ["Invoice/CM #", "Quote", "Quote #", "Amount", "Accounts Receivable Amount", "Number of Distributions"]
    good = [["Q1", "TRUE", "Q1", "-10.00", "15.00", "2"], ["Q1", "TRUE", "Q1", "-5.00", "15.00", "2"]]
    assert cq.lint_rows(header, good) == []
    assert any("not TRUE" in p for p in cq.lint_rows(header, [good[0][:1] + ["FALSE"] + good[0][2:], good[1]]))
    assert any("not TRUE" in p for p in cq.lint_rows(header, [good[0][:1] + [""] + good[0][2:], good[1]]))
    assert any("Receivable" in p for p in cq.lint_rows(header, [["Q1", "TRUE", "Q1", "-10.00", "99.00", "2"], good[1]]))
    assert any("Distributions" in p for p in cq.lint_rows(header, [["Q1", "TRUE", "Q1", "-10.00", "10.00", "5"]]))
    assert any("fields" in p for p in cq.lint_rows(header, [good[0][:4]]))
    assert any("no quote column" in p for p in cq.lint_rows(["Invoice/CM #", "Amount"], [["Q1", "-1"]]))


def test_a_template_without_the_quote_column_or_the_other_needed_columns_is_refused_and_the_owners_file_wins(client, monkeypatch, tmp_path):
    _on(monkeypatch, DB_DIR=tmp_path)
    (tmp_path / "sage_templates").mkdir()
    tpl = tmp_path / "sage_templates" / "sales_journal_quote.csv"
    sid, r = _approved(client)
    tpl.write_text("Customer ID,Invoice/CM #,Date,Quantity,Description,Unit Price,Amount\n", encoding="utf-8")
    refused = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR"))
    assert refused.status_code == 409 and "no Quote column" in refused.json()["detail"] and "real invoices" in refused.json()["detail"]
    tpl.write_text("Customer ID,Invoice/CM #,Quote,Quote #,Date,Quantity,Description,Unit Price,Amount\n", encoding="utf-8")
    lacking = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR"))
    assert lacking.status_code == 409 and "lacks" in lacking.json()["detail"] and "accounts receivable amount" in lacking.json()["detail"]
    real = (settings.DATA_DIR / "sage_templates" / "sales_journal_quote.csv").read_text(encoding="utf-8")
    tpl.write_text("# Karissa's export header\n" + real.replace(",Quote,", ",QUOTE,", 1), encoding="utf-8")
    ok = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()
    rows = _csv_rows(ok["csv"])
    assert "owner file" in ok["template_used"] and rows[0][8] == "QUOTE" and all(row[8] == "TRUE" for row in rows[1:])             # hard-coded whatever the case of the header
    assert sorted(p.name for p in tmp_path.iterdir()) == ["sage_templates"] and [p.name for p in (tmp_path / "sage_templates").iterdir()] == ["sales_journal_quote.csv"]      # nothing was written under the data folder


def _approve_one(client, item_id, desc="Plate 5in", qty=1):
    r = rfqs.create({"customer": "Owens Corning Insulating Systems Canada LP", "subject": "f", "contact_email": "b@c.test", "items": [{"description": "x", "quantity": 1}]}, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    sheet = client.post("/api/v1/quote-sheets", json={"items": [{"description": desc, "quantity": qty, "unit_cost": "10", "origin": "US", "item_id": item_id}], "freight": "1", "rfq_id": r["id"]}, headers=H("OPERATOR")).json()
    adm = H("OPERATOR", APPROVER)
    client.post(f"/api/v1/quote-sheets/{sheet['id']}/pick", json={"item": 1, "multiplier": "2.0"}, headers=adm)
    client.post(f"/api/v1/quote-sheets/{sheet['id']}/approve", headers=adm)
    return sheet["id"]


def test_an_item_with_no_known_sage_item_id_and_a_taxed_customer_are_refused_in_plain_words(client, monkeypatch):
    _on(monkeypatch)
    nope = client.get(f"/api/v1/quote-sheets/{_approve_one(client, None)}/sage-quote-csv", headers=H("OPERATOR"))
    assert nope.status_code == 409 and "Item 1" in nope.json()["detail"] and "PIPE" in nope.json()["detail"]
    assert client.get(f"/api/v1/quote-sheets/{_approve_one(client, 'MYSTERY')}/sage-quote-csv", headers=H("OPERATOR")).status_code == 409
    sid = _approve_one(client, "pipe")                                                       # the item ID is matched without regard to case
    assert client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).status_code == 200
    monkeypatch.setattr(settings, "SAGE_QUOTE_SALES_TAX_ID", "006")
    taxed = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR"))
    assert taxed.status_code == 409 and "006" in taxed.json()["detail"] and "person" in taxed.json()["detail"]


def test_an_exempt_customer_gets_sages_first_non_taxable_line_and_descriptions_are_made_safe_to_import(client, monkeypatch):
    _on(monkeypatch, SAGE_QUOTE_SALES_TAX_ID="EXEMPT")
    sid = _approve_one(client, "PIPE", desc='=cmd|" /C calc"!A0 5" pipe, sch 40 "x"\nline two', qty=2)
    rows = _csv_rows(client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()["csv"])
    header, data = rows[0], rows[1:]
    col = header.index
    assert len(data) == 2 and data[0][col("Invoice/CM Distribution")] == "0" and data[0][col("G/L Account")] == "70000" and data[0][col("Description")] == "NON TAXABLE SALES" and data[0][col("Sales Tax Agency ID")] == "EXEMPT"
    assert data[0][col("Amount")] == "0.00" and data[0][col("Item ID")] == "" and data[0][col("Tax Type")] == "0" and all(r_[col("Number of Distributions")] == "2" and r_[col("Sales Tax ID")] == "EXEMPT" for r_ in data)
    desc = data[1][col("Description")]
    assert '"' not in desc and "\n" not in desc and "5in pipe" in desc and desc.startswith("TEST ONLY - ") and not desc.startswith("=") and float(data[1][col("Accounts Receivable Amount")]) == pytest.approx(-float(data[1][col("Amount")]))


def test_an_approver_can_set_a_final_price_by_hand_with_a_note_and_the_quote_and_file_use_it(client, monkeypatch):
    _on(monkeypatch)
    sid = None
    r = rfqs.create({"customer": "Owens Corning Insulating Systems Canada LP", "subject": "f", "contact_email": "b@c.test", "items": [{"description": "x", "quantity": 1}]}, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    sheet = client.post("/api/v1/quote-sheets", json={"items": [{"description": "Flex hose", "quantity": 2, "unit_cost": "100", "origin": "US", "item_id": "PIPE"}], "freight": "10", "rfq_id": r["id"]}, headers=H("OPERATOR")).json()
    sid, adm = sheet["id"], H("OPERATOR", APPROVER)
    full = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]
    option = float(next(o["price"] for o in full["options"] if o["multiplier"] == "2.0"))
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0", "price": str(option + 100)}, headers=adm).status_code == 422                 # no note
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0", "price": "0", "note": "customer deal"}, headers=adm).status_code == 422
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0", "price": str(option * 4), "note": "too high"}, headers=adm).status_code == 422
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0", "price": str(option + 100), "note": "rounded up for freight"}, headers=H("MANAGER")).status_code == 403
    done = client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0", "price": f"{option + 100:.2f}", "note": "rounded up for freight"}, headers=adm).json()["items"][0]
    assert done["price_overridden"] is True and float(done["picked_price"]) == pytest.approx(option + 100) and done["price_note"] == "rounded up for freight"
    seen = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("OPERATOR")).json()["items"][0]
    assert seen["price_overridden"] is True and seen["picked_price"] is None and seen["price_note"] is None                                             # money stays hidden from people who may not see it
    client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm)
    q = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()
    assert float(q["lines"][0]["amount"]) == pytest.approx(option + 100) and float(q["total"]) == pytest.approx(option + 100)
    rows = _csv_rows(client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()["csv"])
    assert float(rows[1][rows[0].index("Amount")]) == pytest.approx(-(option + 100))
    cleared = client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "the customer asked for another change"}, headers=H("MANAGER")).json()
    assert cleared["items"][0]["price_overridden"] is False


def test_the_sage_paste_block_is_offered_only_when_every_item_id_is_mapped_and_lists_the_rest(client):
    sid, r = _approved(client)
    ok = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()
    assert ok["paste_ready"] is True and ok["unmapped_items"] == [] and client.get(f"/api/v1/quote-sheets/{sid}/sage-quote.xlsx", headers=H("OPERATOR")).status_code == 200
    from app.config import settings

    old = settings.SAGE_ITEM_MAP
    settings.SAGE_ITEM_MAP = '{"PIPE": ["30000", "1"]}'
    try:
        bad = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()
        assert bad["paste_ready"] is False and [u["item_id"] for u in bad["unmapped_items"]] == ["FAB-WORK"] and "not a Sage item ID" in bad["unmapped_items"][0]["reason"]
        x = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote.xlsx", headers=H("OPERATOR"))
        assert x.status_code == 409 and "item 2" in x.text
    finally:
        settings.SAGE_ITEM_MAP = old
    assert settings.SAGE_QUOTE_CSV_ENABLED is False


def test_a_sheet_saved_from_the_request_panel_has_only_an_rfq_id_and_follows_the_job_made_from_it(client):
    from app.services import job_checklist
    from app.services.coordination import jobs

    r = rfqs.create({"customer": "Panel Co", "subject": "panel", "items": [{"description": "Flex hose", "quantity": 3}]}, {"email": "x@alliedweldingsystems.com", "role": "OPERATOR"}, announce=False)
    items = [{"description": "Flex hose 5in", "quantity": 3, "unit_cost": "500", "vendor": VENDOR, "weight": "30", "item_id": "PIPE"}]
    op = H("OPERATOR")
    res = client.post("/api/v1/quote-sheets", json={"items": items, "freight": "400", "rfq_id": r["id"]}, headers=op)
    assert res.status_code == 201, res.text
    sheet = res.json()
    assert sheet["viewer"]["can_see_cost"] is False
    assert sheet["rfq_id"] == r["id"] and not sheet.get("job_id")
    assert all(i.get("unit_cost") is None and i.get("tariff") is None and i.get("total_cost") is None and i.get("options") is None for i in sheet["items"])
    assert not sheet.get("totals") and not sheet.get("freight")
    assert client.post("/api/v1/quote-sheets", json={"items": items, "rfq_id": 999999}, headers=op).status_code == 404
    assert client.post("/api/v1/quote-sheets", json={"items": items, "rfq_id": r["id"]}, headers=H("VIEWER")).status_code == 403
    j = jobs.from_rfq(r["id"], {"email": "x@alliedweldingsystems.com", "role": "OPERATOR"})
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        row = db.get(JobDB, j["id"])
        assert [sid for sid, _ in job_checklist._sheets(row)] == [sheet["id"]]
    assert next(s for s in jobs.get(j["ref"])["checklist"] if s["key"] == "quote_sheet")["action"]["label"] == "Open the quote sheet"
