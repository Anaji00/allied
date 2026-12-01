"""The Sage Sales Journal file we stage must have EXACTLY Allied's real Sage 50 export header: 69 columns, these names, this order, this capitalisation. The header is checked against the list written down from
Karissa's real export (column names only; no customer data and no row from that file is used here). Rows come from invented data. Export only: nothing is written to Sage."""
import csv
import io

from app.config import settings
from tests.test_customer_quote import H, _approved, _on, client  # noqa: F401  (the same fixtures)

REAL_HEADER = ["Customer ID", "Customer Name", "Invoice/CM #", "Apply to Invoice Number", "Credit Memo", "Progress Billing Invoice", "Date", "Ship By", "Quote", "Quote #", "Quote Good Thru Date",
               "Drop Ship", "Ship to Name", "Ship to Address-Line One", "Ship to Address-Line Two", "Ship to City", "Ship to State", "Ship to Zipcode", "Ship to Country", "Customer PO", "Ship Via",
               "Ship Date", "Date Due", "Discount Amount", "Discount Date", "Displayed Terms", "Sales Representative ID", "Accounts Receivable Account", "Accounts Receivable Amount", "Sales Tax ID",
               "Invoice Note", "Note Prints After Line Items", "Statement Note", "Stmt Note Prints Before Ref", "Internal Note", "Beginning Balance Transaction", "AR Date Cleared in Bank Rec",
               "Number of Distributions", "Invoice/CM Distribution", "Apply to Invoice Distribution", "Apply To Sales Order", "Apply to Proposal", "Quantity", "SO/Proposal Number", "Item ID",
               "Serial Number", "SO/Proposal Distribution", "Description", "G/L Account", "GL Date Cleared in Bank Rec", "Unit Price", "Tax Type", "UPC / SKU", "Weight", "Amount", "Inventory Account",
               "Inv Acnt Date Cleared In Bank Rec", "Cost of Sales Account", "COS Acnt Date Cleared In Bank Rec", "Cost of Sales Amount", "Job ID", "Sales Tax Agency ID", "Transaction Period",
               "Transaction Number", "Receipt Number", "Return Authorization", "Voided by Transaction", "Recur Number", "Recur Frequency"]


def test_the_shipped_template_header_is_exactly_the_real_header():
    assert len(REAL_HEADER) == 69 and len(set(REAL_HEADER)) == 69
    text = (settings.DATA_DIR / "sage_templates" / "sales_journal_quote.csv").read_text(encoding="utf-8")
    assert next(csv.reader(io.StringIO(text))) == REAL_HEADER


def test_the_staged_file_has_the_real_header_crlf_no_bom_unpadded_dates_and_the_sign_rules(client, monkeypatch):
    _on(monkeypatch)
    sid, _ = _approved(client)
    out = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()
    text = out["csv"]
    assert not text.startswith("﻿") and text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == REAL_HEADER and all(len(r) == 69 for r in rows)
    col = REAL_HEADER.index
    for r in rows[1:]:
        assert r[col("Quote")] == "TRUE" and r[col("Accounts Receivable Account")] == "<Cash Basis>" and r[col("Credit Memo")] == "FALSE" and r[col("Recur Number")] == "0"
        assert float(r[col("Amount")]) < 0 and float(r[col("Unit Price")]) > 0 and "," not in r[col("Amount")] and r[col("Amount")].count(".") == 1 and len(r[col("Amount")].split(".")[1]) == 2
        for c in ("Date", "Quote Good Thru Date", "Date Due", "Discount Date"):
            m, d, y = r[col(c)].split("/")
            assert str(int(m)) == m and str(int(d)) == d and len(y) == 2                                                   # M/D/YY with no zero padding, as Sage writes it
    assert out["file_name"].startswith("TEST-ONLY") and settings.SAGE_QUOTE_CSV_ENABLED is True                           # on only inside this test; off by default everywhere else
