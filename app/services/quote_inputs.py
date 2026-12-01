"""Reading the two inputs of a quote sheet out of pasted text: the vendor quote's item lines, and the forwarder's freight amount.

Rules only (no AI): supplier prices never leave the building. Every figure is a SUGGESTION for a person to confirm against the document; a figure the rules cannot find is left out, never guessed, and the
sheet can always be typed by hand. A line whose amount is not quantity x price, or a sum that is not the quote's total, is said so. Text is capped and read line by line, so a hostile paste cannot make it slow."""
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from app.services.quote_sheet import NEEDS_CONFIRM

MAX_CHARS = 60000
MAX_LINES = 400
MAX_LINE = 400
_MONEY = re.compile(r"\$?\s?\d[\d,]{0,15}\.\d{2}(?!\d)")
_QTY_END = re.compile(r"(?<![\w.])(\d{1,6}(?:\.\d{1,3})?)\s{0,3}(?:pcs?|pieces?|ea|each|units?|sets?|lots?)?\s{0,3}$", re.I)
_ROWNO = re.compile(r"^\s{0,3}\d{1,3}[.)]?\s{1,6}(?=\S)")
_SKIP = re.compile(r"(?i)sub\s?total|grand\s?total|\btotal\b|\bfreight\b|\bshipping\b|\btax\b|\bdeposit\b|\bbalance\b|\bpayment\b|\bdiscount\b|\bhandling\b")
_FOREIGN = re.compile(r"(?i)\b(?:CNY|RMB|CAD|EUR|GBP|JPY|MXN)\b|[¥€£]")
_TOTAL_LINE = re.compile(r"(?i)\b(?:grand\s+)?total\b(?!\s+(?:weight|qty|quantity|packages|pieces))")


def _money(token: str) -> Decimal:
    return Decimal(re.sub(r"[^\d.]", "", token))


def _lines(text: str) -> List[str]:
    t = str(text or "")[:MAX_CHARS]
    t = re.sub(r"[ \t\r\f\v]+", " ", t.replace(" ", " "))
    return [ln.strip()[:MAX_LINE] for ln in t.split("\n")[:MAX_LINES] if ln.strip()]


def _foreign(text: str) -> Optional[str]:
    m = _FOREIGN.search(text or "")
    return ("The text mentions " + m.group(0) + ". Allied works in US dollars only: check that these prices are dollars.") if m else None


def read_vendor_lines(text: str) -> Dict[str, Any]:
    """Item lines like "1  Flex hose 5in x 120in   2   $1,040.00   $2,080.00": description, quantity, unit price, amount. Returns {lines, total, sum_of_lines, warnings, check}."""
    out: List[Dict[str, Any]] = []
    total: Optional[Decimal] = None
    warnings: List[str] = []
    lines = _lines(text)
    for raw in lines:
        found = list(_MONEY.finditer(raw))
        if _TOTAL_LINE.search(raw) and not re.search(r"(?i)sub\s?total", raw) and found:
            total = _money(found[-1].group(0))
            continue
        if len(found) < 2 or _SKIP.search(raw):
            continue
        unit_m, amt_m = found[-2], found[-1]
        prefix = raw[:unit_m.start()].rstrip(" |:x*-")
        unit, amt = _money(unit_m.group(0)), _money(amt_m.group(0))
        qm = _QTY_END.search(prefix)
        derived = False
        if qm:
            try:
                qty = Decimal(qm.group(1))
            except InvalidOperation:
                continue
            desc = prefix[:qm.start()]
        elif unit > 0 and (amt / unit) == (amt / unit).to_integral_value() and amt / unit > 0:
            qty, desc, derived = amt / unit, prefix, True
        else:
            continue
        desc = _ROWNO.sub("", desc).strip(" |:-x*")
        if len(re.findall(r"[A-Za-z]", desc)) < 3 or qty <= 0:
            continue
        notes = []
        if abs(qty * unit - amt) > Decimal("0.02"):
            notes.append("The amount is not quantity x unit price.")
        if derived:
            notes.append("The quantity was worked out from the amount and the price.")
        out.append({"description": desc[:300], "quantity": f"{qty:f}", "unit_cost": f"{unit:f}", "amount": f"{amt:f}", "check": NEEDS_CONFIRM, "notes": notes})
    total_sum = sum((Decimal(o["amount"]) for o in out), Decimal(0))
    if not out:
        warnings.append("No item lines could be read. Type the items by hand.")
    if total is not None and out and abs(total - total_sum) > Decimal("0.05"):
        warnings.append(f"The lines add up to {total_sum:.2f} but the quote's total is {total:.2f}. A line was missed or misread, or the total includes freight or tax: check each line.")
    f = _foreign(" ".join(lines))
    if f:
        warnings.append(f)
    return {"lines": out, "total": None if total is None else f"{total:f}", "sum_of_lines": f"{total_sum:f}", "warnings": warnings, "check": NEEDS_CONFIRM if out else None}


def read_freight(text: str) -> Dict[str, Any]:
    """The forwarder's quoted freight in a reply. {amount: "850.00" | None, candidates: [{label, amount}], warnings, check}. An amount is chosen only when it is the only one, or the only one on a "total" line;
    when several amounts compete they are all listed and none is chosen."""
    from app.services.pipelines import clean_email_text

    try:
        body = clean_email_text(str(text or "")[:MAX_CHARS])
    except Exception:  # noqa: BLE001
        body = str(text or "")[:MAX_CHARS]
    cands: List[Dict[str, str]] = []
    seen = set()
    for raw in _lines(body):
        for m in _MONEY.finditer(raw):
            amt = _money(m.group(0))
            label = (raw[:m.start()].strip(" :-|$") or raw)[:80]
            key = (label.casefold(), amt)
            if key in seen:
                continue
            seen.add(key)
            cands.append({"label": label, "amount": f"{amt:.2f}"})
    warnings: List[str] = []
    chosen: Optional[str] = None
    distinct = {c["amount"] for c in cands}
    totals = [c for c in cands if re.search(r"(?i)\btotal\b", c["label"])]
    if len(distinct) == 1:
        chosen = cands[0]["amount"]
    elif len({c["amount"] for c in totals}) == 1:
        chosen = totals[0]["amount"]
    elif not cands:
        warnings.append("No freight amount was found in the reply. Type it in.")
    else:
        warnings.append("Several amounts are in the reply and none is clearly the total. Choose the right one.")
    f = _foreign(body)
    if f:
        warnings.append(f)
    return {"amount": chosen, "candidates": cands[:20], "warnings": warnings, "check": NEEDS_CONFIRM if cands else None}
