"""The quote that goes to the customer, built from an APPROVED quote sheet: a PDF, an email draft, and the layout for typing or importing it into Sage 50.

The customer sees only: what Allied will supply, the quantity, the price Athish or Doug chose for each item, the total, the terms and how long the prices hold. Never the vendor, the vendor's cost, the tariff, the freight,
the tax or the multipliers. Destination inland freight is not in the prices: the quote says it is added at invoicing and confirmed with the customer first. Nothing here sends anything or writes to Sage."""
import csv
import io
import os
import re
import threading
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.database import SessionLocal
from app.core.money import safe_text
from app.models.db_models import LandedCostSheetDB
from app.services.quote_sheet import QuoteError, _toks

INLAND = "Destination inland freight is not included in these prices. It is added at invoicing, and we will confirm it with you first."
_customers: Dict[str, Any] = {"stamp": None, "map": {}}
_lock = threading.Lock()


def _customer_master(name: Any) -> Dict[str, str]:
    path = settings.MASTER_CUSTOMERS_PATH
    try:
        stamp = (str(path), os.path.getmtime(path))
    except OSError:
        return {}
    with _lock:
        if _customers["stamp"] != stamp:
            found: Dict[frozenset, List[Dict[str, str]]] = {}
            with open(path, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    k = _toks(row.get("customer_name"))
                    if k:
                        found.setdefault(k, []).append(row)
            _customers.update(stamp=stamp, map={k: v[0] for k, v in found.items() if len(v) == 1})
        return dict(_customers["map"].get(_toks(name), {}))


_ORIGIN_COST = re.compile(r"(?i)(?<![a-z])(?:china|chinese|shenzhen|shanghai|shandong|zibo|ningbo|qingdao|guangzhou|tianjin|taiwan|ex[\s-]?works|exw|fob|cif|factory|vendor|supplier|cost|tariff|markup|mark-up|margin|proforma|landed|made\s+in|overseas)(?![a-z])|\$\s?\d")


def scrub_problems(pairs: List[tuple], vendors: Any = ()) -> List[str]:
    """What must not be on a customer's quote: a vendor's name, a hint of where it is made, or a cost. [(label, text)] in, plain sentences out (empty when clean). Names are compared the way the drawing check does, so a
    name split by spaces, dots or invisible letters is still found."""
    from app.services import quote_sheet as qs
    from app.services.coordination import blind

    from app.services import redaction

    try:
        known = blind.vendor_names()
    except Exception:  # noqa: BLE001 - the list is a help: the vendor master below is still checked
        known = []
    names = sorted({*qs.vendor_names(), *known, *[str(v) for v in vendors if v]})
    out: List[str] = []
    for label, text in pairs:
        text = str(text or "")
        hits = blind.found(text, names, min_len=3)
        folded = redaction.fold(text)                                                # the same fold as the drawing check: spaces, dots and invisible letters do not hide a name
        hits += [n for n in names if n not in hits and len(redaction.fold(n)) >= 4 and not redaction.fold(n).startswith("allied") and redaction.fold(n) in folded]
        from app.services.ai.masking import _fold_map, fuzzy_spans

        fmap, fidx = _fold_map(text)
        hits += [n for n in names if n not in hits and fuzzy_spans(fmap, fidx, n, loose=True)]                       # a misspelt or sound-alike vendor name ("Nibrok", "Nye brock") is caught too
        word = _ORIGIN_COST.search(re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", text))
        if hits:
            out.append(f"{label} names a vendor ({', '.join(sorted(set(hits))[:3])}). A customer is never told who makes the part: take the name out.")
        elif word:
            out.append(f"{label} says \"{word.group(0).strip()}\", which hints at where it is made or what it costs. Take it out of the description.")
    return out


def _unit(price: Decimal, qty: Decimal) -> Decimal:
    return (price / qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _unit_text(u: Decimal) -> str:
    s = f"{u:f}"
    whole, _, frac = s.partition(".")
    frac = frac.rstrip("0")
    return f"{int(whole):,}.{(frac + '00')[:max(2, len(frac))]}"


def reference(sheet_id: int, created: Any = None) -> str:
    """The quote number the way Allied's Sage numbers a quote: MMDDYYYY-n, n being the order of that day's quote sheets (the business day the sheet was made)."""
    from app.services.coordination.ball import _local_date

    with SessionLocal() as db:
        row = db.get(LandedCostSheetDB, sheet_id)
        made = created or (row.created_at if row is not None else None)
        day = _local_date(made) if made else None
        if not day:
            return f"Q-{sheet_id}"
        n = 0
        for r in db.query(LandedCostSheetDB).filter(LandedCostSheetDB.id <= sheet_id).order_by(LandedCostSheetDB.id).all():
            if isinstance(r.lines, dict) and r.lines.get("kind") == "quote_sheet" and r.created_at and _local_date(r.created_at) == day:
                n += 1
    y, m, d = day.split("-")
    return f"{m}{d}{y}-{max(n, 1)}"


def build(sheet_id: int) -> Dict[str, Any]:
    """Everything the customer quote prints, from the frozen (approved) sheet. 409 until the sheet is approved."""
    from app.services.coordination import jobs, notify, rfqs

    with SessionLocal() as db:
        row = db.get(LandedCostSheetDB, sheet_id)
        body = row.lines if row is not None else None
        if not isinstance(body, dict) or body.get("kind") != "quote_sheet":
            raise QuoteError(404, "No such quote sheet.")
        if not body.get("approved"):
            raise QuoteError(409, "The quote can be made only after Athish or Doug has approved the sheet.")
        snap, picks = body["approved"]["snapshot"], body.get("picks") or {}
        approval = body["approved"]
        rfq_id, job_id, created = row.rfq_id, row.job_id, row.created_at
        vendors_typed = [str(i.get("vendor") or "") for i in body.get("items", []) if isinstance(i, dict)]
    customer, email = "", ""
    try:
        if rfq_id:
            r = rfqs.get(rfq_id)
            customer, email = str(r.get("customer") or ""), str(r.get("contact_email") or "")
        if not customer and job_id:
            customer = str(jobs.get(job_id).get("customer") or "")
    except (LookupError, ValueError):
        pass
    master = _customer_master(customer) if customer else {}
    from app.services.coordination.ball import _local_date

    problems = scrub_problems([(f"Item {it['item']}", it["description"]) for it in snap["items"]], vendors_typed)
    if problems:
        raise QuoteError(422, " ".join(problems))
    # the quote is dated the day it was approved, and its prices hold from then: a reprint or a late send never moves either
    approved_day = approval.get("date") or _local_date(datetime.fromisoformat(approval["at"])) or notify.today().isoformat()
    today = datetime.strptime(approved_day, "%Y-%m-%d").date()
    items: List[Dict[str, Any]] = []
    total = Decimal(0)
    for it in snap["items"]:
        pick = picks.get(str(it["item"]))
        opt = next((o for o in it["options"] if pick and o["multiplier"] == pick["multiplier"]), None)
        if opt is None:
            raise QuoteError(409, f"Item {it['item']} has no chosen price.")
        qty, price = Decimal(it["quantity"]), Decimal(((pick or {}).get("override") or {}).get("price") or opt["price"])
        items.append({"n": it["item"], "item_id": it.get("item_id"), "description": it["description"], "quantity": it["quantity"], "unit_price": f"{_unit(price, qty):f}", "unit_price_text": _unit_text(_unit(price, qty)), "amount": f"{price:f}"})
        total += price
    ref = reference(sheet_id, created)
    valid = datetime.strptime(approval["valid_until"], "%Y-%m-%d").date() if approval.get("valid_until") else today + timedelta(days=max(1, int(getattr(settings, "QUOTE_VALID_DAYS", 30))))
    return {"sheet_id": sheet_id, "reference": ref, "date": today.isoformat(), "valid_until": valid.isoformat(), "customer": customer or None, "customer_id": master.get("customer_id") or None,
            "address": master.get("billing_address") or None, "contact_name": master.get("contact_name") or None, "contact_email": email or None,                                              # only the person who asked: the master file's mailbox is often accounts payable
            "terms": master.get("payment_terms") or None, "shipping_address": master.get("shipping_address") or None, "shipping_method": master.get("shipping_method") or None, "sales_rep": master.get("sales_rep") or None, "items": items, "total": f"{total:f}", "notes": [INLAND], "currency": "USD"}


def _say(iso: str) -> str:
    """"Nov 26, 2026": always with the year (a quote is kept and reread long after)."""
    d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
    return f"{('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[d.month - 1]} {d.day}, {d.year}"


def pdf_bytes(sheet_id: int) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.services import order_documents as od

    q = build(sheet_id)
    with od._pdf_lock:
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.5 * inch, rightMargin=0.5 * inch, topMargin=0.5 * inch, bottomMargin=0.5 * inch, title=f"Quotation {q['reference']}")
        base = getSampleStyleSheet()["Normal"]
        font = od._base_font(q["customer"], q["address"], q["contact_name"], *[i["description"] for i in q["items"]])
        small = ParagraphStyle("s", parent=base, fontName=font, fontSize=8, leading=10)
        right = ParagraphStyle("r", parent=small, alignment=2)
        title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=18, leading=22, alignment=2)
        head = Table([[Paragraph(od.LETTERHEAD, small), Paragraph(f"<font size='9'>Quote No.: <b>{od._x(q['reference'])}</b><br/>Date: {od._x(_say(q['date']))}<br/>Prices good until: {od._x(_say(q['valid_until']))}</font>", right)],
                      ["", Paragraph("QUOTATION", title)]], colWidths=[4.2 * inch, 3.3 * inch])
        head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        to = "<br/>".join(x for x in (f"<b>{od._x(q['customer'] or '')}</b>" if q["customer"] else "", od._x(q["address"] or ""), (f"Attn: {od._x(q['contact_name'])}" if q["contact_name"] else "")) if x)
        parties = Table([[Paragraph("<b>Quote for:</b>", small), Paragraph("<b>Terms</b>", small)], [Paragraph(to or "&nbsp;", small), Paragraph(od._x(q["terms"] or ""), small)]], colWidths=[4.6 * inch, 2.9 * inch])
        rows = [["Item", "Description", "Qty", "Unit price", "Amount"]]
        for i in q["items"]:
            rows.append([str(i["n"]), Paragraph(od._x(i["description"]).replace("\n", "<br/>"), small), od._qty(i["quantity"]) if hasattr(od, "_qty") else i["quantity"], i["unit_price_text"], od._money(i["amount"])])
        rows.append(["", "", "", Paragraph("<b>TOTAL (USD)</b>", small), od._money(q["total"])])
        table = Table(rows, colWidths=[0.5 * inch, 3.9 * inch, 0.7 * inch, 1.2 * inch, 1.2 * inch], repeatRows=1)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                                   ("ALIGN", (2, 1), (-1, -1), "RIGHT")]))
        els = [head, Spacer(1, 8), parties, Spacer(1, 10), table, Spacer(1, 12), Paragraph("<b>NOTES</b>", small)]
        els += [Paragraph(f"{n}) {od._x(t)}", small) for n, t in enumerate(q["notes"], 1)]
        els += [Paragraph(f"{len(q['notes']) + 1}) All prices are in US dollars and are good until {od._x(_say(q['valid_until']))}.", small)]
        doc.build(els)
        return buf.getvalue()


def mapping_check(q: Dict[str, Any]) -> Dict[str, Any]:
    """Is every quote item's Sage item ID known to Allied's Sage (SAGE_ITEM_MAP)? Lists the ones that are not, with the reason, so nothing is pasted with a guessed ID."""
    imap = _item_map()
    unmapped = []
    for i in q["items"]:
        iid = str(i.get("item_id") or "").strip()
        if not iid:
            unmapped.append({"item": i["n"], "item_id": None, "description": i["description"], "reason": "No Sage item ID is set on this item."})
        elif iid.upper() not in imap:
            unmapped.append({"item": i["n"], "item_id": iid, "description": i["description"], "reason": f"{iid} is not a Sage item ID Allied's Sage knows."})
    return {"ok": not unmapped, "unmapped": unmapped, "known_ids": sorted(imap)}


def sage_quote_rows(sheet_id: int) -> Dict[str, Any]:
    """The quote in the order of Sage 50's Quotes screen, for typing or pasting: one header block and one row per item. Staged for a person; nothing is written to Sage."""
    q = build(sheet_id)
    chk = mapping_check(q)
    return {"paste_ready": chk["ok"], "unmapped_items": chk["unmapped"], "known_sage_item_ids": chk["known_ids"],
            "sage_items": [{"item": i["n"], "item_id": str(i["item_id"]).upper()} for i in q["items"] if i.get("item_id") and str(i["item_id"]).upper() in set(chk["known_ids"])],
            "header": {"customer_id": q["customer_id"], "customer": q["customer"], "quote_reference": q["reference"], "date": q["date"], "good_thru": q["valid_until"], "terms": q["terms"]},
            "lines": [{"item": i["n"], "description": i["description"], "quantity": i["quantity"], "unit_price": i["unit_price"], "amount": i["amount"]} for i in q["items"]], "total": q["total"], "reminder": INLAND}


def sage_paste_xlsx(sheet_id: int) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    s = sage_quote_rows(sheet_id)
    if not s["paste_ready"]:
        raise QuoteError(409, "The Sage paste sheet is not offered yet: " + "; ".join(f"item {u['item']}: {u['reason']}" for u in s["unmapped_items"]) + " Set the Sage item ID on each item first.")
    wb = Workbook()
    ws = wb.active
    ws.title = "Sage quote"
    for k, v in (("Customer ID", s["header"]["customer_id"]), ("Customer", s["header"]["customer"]), ("Quote reference", s["header"]["quote_reference"]), ("Date", s["header"]["date"]), ("Good thru", s["header"]["good_thru"]), ("Terms", s["header"]["terms"])):
        ws.append([k, safe_text(v) if v else ""])
    ws.append([])
    ws.append(["Item", "Description", "Quantity", "Unit price", "Amount"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for ln in s["lines"]:
        ws.append([ln["item"], safe_text(ln["description"]), float(ln["quantity"]), float(ln["unit_price"]), float(ln["amount"])])
    ws.append([])
    ws.append(["", "TOTAL", "", "", float(s["total"])])
    ws.append(["", safe_text(s["reminder"])])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def email_draft(sheet_id: int, to: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """A draft email to the customer with the quote PDF; a person reads and sends it. Nothing is sent here."""
    from app.core.audit import audit_log
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    q = build(sheet_id)
    addr = str(to or q["contact_email"] or "").strip()
    import re

    if not re.fullmatch(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}", addr):
        raise QuoteError(422, "Give the customer's email address as a plain address (name@company.com): none is on file for this request.")
    lines = ["Hello,", "", f"Please find our quote {q['reference']} attached. The prices are in US dollars and are good until {_say(q['valid_until'])}.", "", q["notes"][0], "",
             "Send us your purchase order when you are ready to go ahead, and we will confirm the lead time.", "", "Thank you,", "Allied Welding Systems"]
    args = {"to": addr, "subject": f"Allied quote {q['reference']}", "body": "\n".join(lines), "_audience": "customer", "_attach": [{"type": "quote_pdf", "id": sheet_id, "name": f"Quote_{q['reference']}.pdf"}],
            "_attachments": [{"name": f"Quote_{q['reference']}.pdf", "size": None}]}
    action = agent._propose(TOOLS["send_email"], args, user)
    audit_log(action="QUOTE_EMAIL_DRAFTED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="to " + addr[:80])
    return {"drafted": True, "action_id": action["id"], "to": addr, "subject": args["subject"], "reference": q["reference"], "message": "Draft saved for approval. Nothing was sent."}


# ----------------------------------------------------------------------------------------------------------------------------- the Sage import file
# OFF by default (SAGE_QUOTE_CSV_ENABLED). Sage 50 takes a quote through its Sales Journal import with the Quote field TRUE; if that field is lost, the row posts as a REAL INVOICE. So: the Quote column is hard-coded
# TRUE, a template without a Quote column is refused, the download is named TEST-ONLY, and the response says which template file was used. Nothing is written to Sage or to the data folder (the template is only read).
# The layout follows a real Sales Journal export from Allied's Sage (69 columns): line Amounts are NEGATIVE, Accounts Receivable Amount is the positive total, A/R Account is the text <Cash Basis>, each line has a Sage item ID with
# its G/L account and tax type, and a customer with an exempt Sales Tax ID gets Sage's first "NON TAXABLE SALES" line (distribution 0).
BANNER = "TEST IN SAGE'S SAMPLE COMPANY ONLY. Never import this file into the real company: a row that loses its Quote flag posts as a real invoice."
NOTE_TEXT = "************PRICE DOES NOT INCLUDE DELIVERY FREIGHT"
KNOWN_TERMS = ("Net 150 Days", "Net 30 Days", "2% 15, Net 90 Days", "Net 15 Days")
SHIP_VIA = ("MOTOR FRT", "UPS", "TRANS ANGENT")
_REQUIRED = ("quote", "quote #", "amount", "accounts receivable amount", "number of distributions", "invoice/cm #")


def _template() -> Dict[str, Any]:
    """The header row to build against: the owner's file in the data folder if present, else the shipped one. Read only. Lines starting with # are comments."""
    from pathlib import Path

    owner = Path(settings.DB_DIR) / "sage_templates" / "sales_journal_quote.csv"
    shipped = Path(settings.DATA_DIR) / "sage_templates" / "sales_journal_quote.csv"
    for path, which in ((owner, "owner file (data/sage_templates)"), (shipped, "shipped header (app/data/sage_templates)")):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if not lines:
            continue
        header = next(csv.reader([lines[0]]))
        return {"header": [h.strip() for h in header], "which": which, "placeholder": "PLACEHOLDER" in text.upper()}
    raise QuoteError(500, "No Sage quote template file was found (data/sage_templates/sales_journal_quote.csv or the shipped default).")


def _item_map() -> Dict[str, Any]:
    import json

    try:
        m = json.loads(settings.SAGE_ITEM_MAP or "{}")
    except ValueError:
        raise QuoteError(500, "The setting SAGE_ITEM_MAP is not valid.")
    return {str(k).upper(): v for k, v in m.items() if isinstance(v, (list, tuple)) and len(v) == 2}


def _clean_text(s: Any) -> str:
    """Sage does not double a quote mark inside a description and would mis-split the row: inch marks become "in", other quote marks go, line breaks become spaces."""
    t = re.sub(r'(?<=\d)\s*"', "in", str(s or ""))
    return " ".join(t.replace('"', "").replace("\r", " ").replace("\n", " ").split())


def _cell(value: Any) -> str:
    """A cell as text: a plain number (a negative amount starts with "-") is left alone, any other text that starts like a formula gets the leading apostrophe."""
    text = str(value if value is not None else "")
    return text if re.fullmatch(r"-?\d+(\.\d+)?", text) else str(safe_text(text))


def _mdy(d: Any) -> str:
    """Sage writes M/D/YY without leading zeros."""
    return f"{d.month}/{d.day}/{d.strftime('%y')}"


def lint_rows(header: List[str], rows: List[List[str]]) -> List[str]:
    """Problems with a staged Sage quote file (empty when none): used before a file is returned and by the tests."""
    low = [h.casefold() for h in header]
    bad: List[str] = []
    for need in _REQUIRED:
        if need not in low:
            bad.append(f"no {need} column")
    if bad:
        return bad
    idx = {n: low.index(n) for n in _REQUIRED}
    for i, row in enumerate(rows, start=1):
        if len(row) != len(header):
            bad.append(f"row {i} has {len(row)} fields, not {len(header)}")
    if bad:
        return bad
    if any(r[idx["quote"]] != "TRUE" for r in rows):
        bad.append("a row has Quote that is not TRUE")
    if any(r[idx["number of distributions"]] != str(len(rows)) for r in rows):
        bad.append("Number of Distributions is not the number of rows")
    total = sum((Decimal(r[idx["amount"]] or "0") for r in rows), Decimal(0))
    if any(Decimal(r[idx["accounts receivable amount"]] or "0") != -total for r in rows):
        bad.append("Accounts Receivable Amount is not minus the sum of the line amounts")
    return bad


def sage_quote_csv(sheet_id: int) -> Dict[str, Any]:
    if not settings.SAGE_QUOTE_CSV_ENABLED:
        raise QuoteError(403, "The Sage import file is switched off, because a row that loses its Quote flag would post as a real invoice. Use the quote PDF and the paste-ready sheet; the owner turns this on for a test in Sage's sample company only (SAGE_QUOTE_CSV_ENABLED).")
    q = build(sheet_id)
    tpl = _template()
    header = tpl["header"]
    low = [h.casefold() for h in header]
    if "quote" not in low:
        raise QuoteError(409, "The template's header row has no Quote column, so no file was made: without it Sage would post the rows as real invoices. Replace the template with a real Sales Journal export header.")
    if sum(1 for h in low if h == "quote") != 1:
        raise QuoteError(409, "The template's header row has more than one column named Quote, so no file was made: only one may be set, and a lost flag would post the rows as real invoices.")
    missing = [n for n in _REQUIRED if n not in low]
    if missing:
        raise QuoteError(409, "The template's header row lacks: " + ", ".join(missing) + ". Replace it with a real Sales Journal export header.")
    imap = _item_map()
    unknown = [str(i["n"]) for i in q["items"] if not i.get("item_id") or str(i["item_id"]).upper() not in imap]
    if unknown:
        raise QuoteError(409, "Item " + ", ".join(unknown) + " has no Sage item ID that Allied's Sage knows (" + ", ".join(sorted(imap)) + "). Set the item ID on each item first.")
    tax_id = str(settings.SAGE_QUOTE_SALES_TAX_ID or "").strip()
    exempt = {x.strip().upper() for x in str(settings.SAGE_QUOTE_EXEMPT_TAX_IDS or "").split(",") if x.strip()}
    if tax_id and tax_id.upper() not in exempt:
        raise QuoteError(409, f"The Sales Tax ID {tax_id} is not one that means no tax is charged. The tax amount is not worked out here, so a person makes this quote in Sage.")
    d = datetime.strptime(q["date"], "%Y-%m-%d").date()
    good = datetime.strptime(q["valid_until"], "%Y-%m-%d").date()
    from app.services.sage_export_service import split_shipping_address

    terms = q["terms"] if q["terms"] in KNOWN_TERMS else ""
    days = re.search(r"Net\s+(\d+)", terms or "")
    due = d + timedelta(days=int(days.group(1))) if days else d
    line1, city, state, zipcode = [_clean_text(x) for x in split_shipping_address(q.get("shipping_address"))]
    customer_text = _clean_text(q["customer"] or "")
    via = q["shipping_method"] if q.get("shipping_method") in SHIP_VIA else ""
    lines: List[Dict[str, Any]] = []
    if tax_id:
        lines.append({"dist": "0", "qty": "0.00", "item": "", "desc": "NON TAXABLE SALES", "gl": "70000", "unit": "0.00", "taxtype": "0", "amount": Decimal("0.00"), "agency": "EXEMPT"})
    for i, it in enumerate(q["items"], start=1):
        gl, ttype = imap[str(it["item_id"]).upper()]
        lines.append({"dist": str(i), "qty": f"{Decimal(it['quantity']):.2f}", "item": str(it["item_id"]).upper(), "desc": "TEST ONLY - " + _clean_text(it["description"]), "gl": str(gl), "unit": it["unit_price"], "taxtype": str(ttype),
                      "amount": -Decimal(it["amount"]), "agency": ""})
    ar_amount = -sum((ln["amount"] for ln in lines), Decimal(0))
    rows: List[List[str]] = []
    for ln in lines:
        v = {"customer id": q["customer_id"] or "", "customer name": customer_text, "invoice/cm #": q["reference"], "credit memo": "FALSE", "progress billing invoice": "FALSE", "date": _mdy(d), "quote": "TRUE",
             "quote #": q["reference"], "quote good thru date": _mdy(good), "drop ship": "FALSE", "ship to name": customer_text, "ship to address-line one": line1, "ship to city": city, "ship to state": state,
             "ship to zipcode": zipcode, "ship via": via, "date due": _mdy(due), "discount amount": "0.00", "discount date": _mdy(d), "displayed terms": terms, "accounts receivable account": settings.SAGE_QUOTE_AR_ACCOUNT,
             "accounts receivable amount": f"{ar_amount:.2f}", "sales tax id": tax_id, "invoice note": NOTE_TEXT, "note prints after line items": "TRUE", "stmt note prints before ref": "FALSE",
             "beginning balance transaction": "FALSE", "number of distributions": str(len(lines)), "invoice/cm distribution": ln["dist"], "apply to invoice distribution": "0", "apply to sales order": "FALSE",
             "apply to proposal": "FALSE", "quantity": ln["qty"], "item id": ln["item"], "so/proposal distribution": "0", "description": ln["desc"], "g/l account": ln["gl"], "unit price": ln["unit"], "tax type": ln["taxtype"],
             "weight": "0.00", "amount": f"{ln['amount']:.2f}", "cost of sales amount": "0.00", "sales tax agency id": ln["agency"], "recur number": "0", "recur frequency": "0"}
        rows.append([_cell(v.get(h, "")) for h in low])
    problems = lint_rows(header, rows)
    if problems:
        raise QuoteError(500, "The Sage file failed its own checks, so none was made: " + "; ".join(problems) + ".")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    w.writerows(rows)
    blanks = [h for h, key in (("Sales Representative ID", "sales representative id"), ("Ship Via", "ship via"), ("Displayed Terms", "displayed terms"), ("Ship to Address-Line One", "ship to address-line one")) if key in low and not rows[0][low.index(key)]]
    if not tax_id:
        blanks.append("Sales Tax ID: TAX NOT CHECKED - confirm the customer's tax status in Sage (no tax line was written)")
    return {"banner": BANNER + ("" if tax_id else " TAX NOT CHECKED: confirm in Sage whether this customer is taxed."), "template_used": tpl["which"], "template_is_placeholder": tpl["placeholder"], "header": header, "rows": len(rows), "csv": buf.getvalue(), "file_name": f"TEST-ONLY-sample-company-sage-quote-{sheet_id}.csv",
            "left_blank": blanks, "note": "Line amounts are negative and Accounts Receivable Amount is the positive total, as in a real export from Allied's Sage. Dates are written M/D/YY. Whether Sage accepts a Quote=TRUE row on import is unconfirmed: test in the sample company first."}
