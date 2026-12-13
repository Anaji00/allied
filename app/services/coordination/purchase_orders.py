"""Purchase orders Allied issues to vendors for a job: one PO per vendor per job. DRAFT -> APPROVED (after a manager approved the design;
the number is assigned here) -> SENT (a person OKs the email draft) -> ACKNOWLEDGED. The number is kept when the customer's order
arrives for the same vendor, so the vendor never gets a second PO. The app never writes to Sage: numbers are above SAGE floors and the
POs reach Sage only through the import files."""

import re
import unicodedata
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.core import status_words
from app.core.logging import logger
from app.models.db_models import PurchaseOrderDB
from app.services import order_documents
from app.services.coordination import files as item_files
from app.services.coordination import jobs, rfqs

_lock = threading.RLock()      # one process, one writer: creating, numbering and approving a PO never run twice at once
_INCOTERMS = {"EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF"}       # the eleven Incoterms 2020
_CUSTOMS_KEYS = ("hts_code", "origin", "uom", "net_kg", "cert_required")
STATUSES = ("DRAFT", "APPROVED", "SENDING", "SENT", "ACKNOWLEDGED", "CANCELLED")


def notify_today():
    """Today in the business time zone (the server's own date can already be tomorrow in the evening)."""
    from app.services.coordination import notify

    return notify.today()


def _iso(at: Optional[datetime]) -> Optional[str]:
    return at.isoformat() if at else None


def _rev_key(v: Any) -> str:
    """'Rev B', 'REV. B', 'Revision B' and 'B.' all mean B: drop the word, punctuation and spaces, ignore case."""
    text = str(v or "").casefold()
    text = re.sub(r"\b(revision|rev)\b\.?", " ", text)
    return re.sub(r"[^0-9a-z]+", "", text)


def _same_rev(a: Any, b: Any) -> bool:
    return _rev_key(a) == _rev_key(b)


def revision_view(r: PurchaseOrderDB) -> List[Dict[str, Any]]:
    """Per line: the drawing revision sent to the vendor (the line's revision once the PO has been sent; the lines are frozen from approval),
    the revision the vendor said it is making, and whether the two differ."""
    acked = (r.revision_marks or {}).get("acked", {}) if isinstance(r.revision_marks, dict) else {}
    went = r.status in ("SENT", "ACKNOWLEDGED")
    out = []
    for i, ln in enumerate(r.lines or [], 1):
        ln = ln if isinstance(ln, dict) else {}
        sent = (ln.get("revision") or None) if went else None
        a = acked.get(str(i)) if isinstance(acked, dict) else None
        a = a if isinstance(a, dict) else None
        out.append({"line": i, "revision_sent": sent, "revision_acked": a.get("revision") if a else None, "acked_by": a.get("by") if a else None,
                    "acked_at": a.get("at") if a else None, "mismatch": bool(went and a and sent and not _same_rev(sent, a.get("revision")))})
    return out


def _job_ref_of(job_id: Any) -> Optional[str]:
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        row = db.get(JobDB, job_id) if job_id else None
        return row.ref if row else None


CURRENCIES = {"USD", "CAD", "CNY", "EUR", "GBP", "JPY", "MXN", "AUD"}


def _currency(value: Any) -> Optional[str]:
    """A currency as typed: three letters from the list the paperwork knows, or blank. Anything else is refused, never guessed."""
    from app.core.usd import only_usd

    try:
        return only_usd(value)
    except ValueError as exc:
        raise jobs.JobError(str(exc))


def effective_currency(r: PurchaseOrderDB) -> Dict[str, Optional[str]]:
    """The PO's own currency when it has been stated; else the one on its vendor payment schedule when there is one; else nothing (never assumed to be dollars)."""
    if r.currency:
        return {"currency": r.currency, "currency_source": "purchase order"}
    try:
        from app.models.db_models import PaymentScheduleDB

        with SessionLocal() as db:
            s = db.query(PaymentScheduleDB).filter(PaymentScheduleDB.po_id == r.id, PaymentScheduleDB.currency.isnot(None)).order_by(PaymentScheduleDB.id.desc()).first()
            if s is not None and s.currency:
                return {"currency": s.currency, "currency_source": "payment schedule"}
    except Exception:  # noqa: BLE001
        pass
    return {"currency": None, "currency_source": None}


def address_check(r: PurchaseOrderDB) -> Dict[str, Any]:
    """The vendor list is the only source of a vendor's address. {master_vendor_email, vendor_email_mismatch}: the list's address ("" when it has none) and whether the address saved on this PO differs from it.
    A mismatch is shown, never resolved silently: the PO is not emailed to either until a person fixes the PO or the list."""
    from app.services import master_vendors

    master = master_vendors.email_for(r.vendor)
    saved = (r.vendor_email or "").strip()
    return {"master_vendor_email": master or None, "vendor_email_mismatch": bool(master and saved and master.lower() != saved.lower()),
            "vendor_not_on_list": bool(saved and not master)}          # the list has no usable address for this vendor (not on it, ambiguous, a blank or damaged cell, or the list cannot be read): the saved address is unconfirmed


def quote_check(r: PurchaseOrderDB) -> Dict[str, Any]:
    """The ONE place a PO's total is set against the vendor's quotation on the same job. {quote_total, quote_currency, quote_date, quote_difference, quote_matches, quote_note}.
    quote_matches is None when there is nothing safe to compare (no quotation, no total, or a different or unknown currency). Used by the PO detail, the job page and the approval row."""
    from app.models.db_models import JobDocumentDB
    from app.services import order_documents

    empty = {"quote_total": None, "quote_currency": None, "quote_date": None, "quote_difference": None, "quote_matches": None, "quote_note": None}
    try:
        with SessionLocal() as db:
            docs = [dict(d.fields or {}) for d in db.query(JobDocumentDB).filter(JobDocumentDB.job_id == r.job_id, JobDocumentDB.kind == "vendor_quote").all()]
    except Exception:  # noqa: BLE001
        return empty
    mine = [f for f in docs if f.get("total") and jobs.same_vendor_name(f.get("vendor", ""), r.vendor)]
    if not mine:
        return empty
    f = sorted(mine, key=lambda x: str(x.get("date") or ""))[-1]
    q_total, q_cur = jobs._amount(f)
    if q_total is None:
        return empty
    po_total = lines_total(r.lines)
    po_cur = effective_currency(r)["currency"]
    out = {**empty, "quote_total": round(q_total, 2), "quote_currency": jobs._cur(q_cur) if q_cur else None, "quote_date": f.get("date")}
    if not po_total or (po_cur and out["quote_currency"] and jobs._cur(po_cur) != out["quote_currency"]) or out["quote_currency"] == "?":
        out["quote_note"] = "The quotation and this purchase order cannot be compared (no PO total yet, or the currencies differ or are unclear)."
        return out
    diff = round(po_total - q_total, 2)
    out["quote_difference"], out["quote_matches"] = diff, abs(diff) < 0.005
    out["quote_note"] = None if out["quote_matches"] else f"This purchase order adds up to {po_total:,.2f}; the vendor's quotation was {q_total:,.2f} ({diff:+,.2f})."
    return out


def send_queued(r: PurchaseOrderDB) -> Optional[Dict[str, Any]]:
    """Set when a person confirmed the send but email is off (draft only) here, so the mail was saved and NOT delivered. The purchase order stays APPROVED. The mark holds only while email is still off:
    once email is on again the purchase order is offered for sending as before."""
    marks = r.revision_marks if isinstance(r.revision_marks, dict) else {}
    q = marks.get("send_queued")
    if not q or r.status != "APPROVED":
        return None
    try:
        from app.services.assistant import agent

        if not str(agent.delivery_note() or "").startswith("Draft only"):
            return None
    except Exception:  # noqa: BLE001
        return None
    return q


def _as_dict(r: PurchaseOrderDB) -> Dict[str, Any]:
    revs = revision_view(r)
    return {**effective_currency(r), "revisions": revs, "revision_mismatch": [x["line"] for x in revs if x["mismatch"]],
            "revision_sent": [x["revision_sent"] for x in revs], "revision_acked": [x["revision_acked"] for x in revs],
            "id": r.id, "job_id": r.job_id, "po_number": r.po_number, "vendor": r.vendor, "vendor_email": r.vendor_email, **address_check(r), "lines": r.lines or [],
            "terms": r.terms, "ship_via": r.ship_via, "good_thru": r.good_thru, "status": r.status, "approved_by": r.approved_by,
            "status_word": ("Waiting to send" if send_queued(r) else status_words.word("po", r.status)), "approved_at": _iso(r.approved_at), "sent_at": _iso(r.sent_at), "action_id": r.action_id,
            "send_queued": send_queued(r), "sent_by_hand": (r.revision_marks or {}).get("sent_by_hand") if isinstance(r.revision_marks, dict) else None,
            "cancelled_at": _iso(r.cancelled_at), "cancel_reason": r.cancel_reason, "incoterm": r.incoterm, "incoterm_place": r.incoterm_place,
            "customs_changed_after_send": (r.revision_marks or {}).get("customs_after_send") if isinstance(r.revision_marks, dict) and r.status in ("SENT", "ACKNOWLEDGED") else None,
            "total": lines_total(r.lines), **quote_check(r), "approval_limit": float(getattr(settings, "PO_APPROVAL_LIMIT", 0.0) or 0.0) or None,
            "needs_admin": bool((float(getattr(settings, "PO_APPROVAL_LIMIT", 0.0) or 0.0) > 0 and lines_total(r.lines) > float(getattr(settings, "PO_APPROVAL_LIMIT", 0.0))
                                 or not_in_dollars(r) is not None) and r.status == "DRAFT"),"approved_by_creator": _same_person(r.approved_by, r.created_by),
            "pdf_url": f"/api/v1/purchase-orders/{r.id}/pdf", "job_ref": _job_ref_of(r.job_id),
            "missing_revision": [i + 1 for i, ln in enumerate(r.lines or []) if isinstance(ln, dict) and not ln.get("revision")]}      # lines with no drawing revision named: a warning, never a block


def _row(db, po_id: int) -> PurchaseOrderDB:
    row = db.get(PurchaseOrderDB, int(po_id)) if 0 < int(po_id) < 2**31 else None
    if row is None:
        raise LookupError(f"No purchase order {po_id}.")
    return row


def for_job(job_id: int) -> List[Dict[str, Any]]:
    with SessionLocal() as db:
        return [_as_dict(r) for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job_id).order_by(PurchaseOrderDB.id).all()]


def _norm(name: str) -> str:
    return jobs.canon_vendor(name)


def _one_email(v: Any) -> str:
    """One email address, or a plain refusal. A list ("a@x.com, b@y.com") or text with spaces is not an address."""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()
    if s and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]{2,}", s):
        raise jobs.JobError("Give one email address for the vendor (no commas, spaces or names).")
    return s[:256]


def find_for_vendor(job_id: int, vendor: str) -> Optional[Dict[str, Any]]:
    want = _norm(vendor)
    for p in for_job(job_id):
        if _norm(p["vendor"]) == want and p["status"] != "CANCELLED":      # a cancelled PO is history: a new one can follow it
            return p
    return None


def _cancelled_for_vendor(job_id: int, vendor: str) -> Optional[Dict[str, Any]]:
    want = _norm(vendor)
    return next((p for p in for_job(job_id) if _norm(p["vendor"]) == want and p["status"] == "CANCELLED"), None)


def get(po_id: int) -> Dict[str, Any]:
    with SessionLocal() as db:
        return _as_dict(_row(db, po_id))


def create(job: Any, vendor: str, user: Dict[str, Any], lines: Optional[List[Dict[str, Any]]] = None, terms: str = "", ship_via: str = "",
           good_thru: str = "", currency: str = "") -> Dict[str, Any]:
    """The PO for this vendor on this job: made once; asking again returns the one that exists (one number per vendor per job).
    Two requests at once still make one: a lock in this process, and a unique index in the database behind it."""
    from app.services.coordination.autopilot import vendor_email

    vendor = re.sub(r"[\x00-\x1f\x7f‪-‮⁦-⁩]+", " ", vendor or "").strip()[:256]
    if not vendor:
        raise jobs.JobError("Say which vendor the purchase order is for.")
    j = jobs.get(job)
    cur = _currency(currency)
    with _lock:
        have = find_for_vendor(j["id"], vendor)
        if have:
            return have
        gone = _cancelled_for_vendor(j["id"], vendor)
        if gone and user.get("role") not in ("ADMIN", "MANAGER"):
            raise jobs.JobError(f"The purchase order to {gone['vendor']} on this job was cancelled ({gone.get('cancel_reason') or 'no reason given'}). A manager raises a new one.")
        if lines is None and j.get("rfq"):
            r = rfqs.get(j["rfq"]["id"])
            lines = order_documents.po_lines([{"quantity": i.get("quantity"), "description": i["description"], "revision": i.get("revision")}
                                              for i in (r.get("items") or []) if isinstance(i, dict) and i.get("description")])
        else:
            lines = _typed_lines(lines or [])
        try:
            with SessionLocal() as db:
                row = PurchaseOrderDB(job_id=j["id"], vendor=vendor, vendor_email=vendor_email(vendor), lines=lines, terms=terms or None,
                                      ship_via=ship_via or None, good_thru=good_thru or None, currency=cur, status="DRAFT", created_by=user.get("email", "system"))
                db.add(row)
                db.commit()
                db.refresh(row)
                return _as_dict(row)
        except IntegrityError:                         # another process made it a moment ago: that one is the PO
            have = find_for_vendor(j["id"], vendor)
            if have:
                return have
            raise


def update(po_id: int, changes: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """Terms, ship via, good-thru and the vendor email can change until it is sent; the lines only while it is still a draft."""
    with _lock, SessionLocal() as db:
        row = _row(db, po_id)
        if row.status == "SENDING":
            raise jobs.JobError("This purchase order is being sent right now; it can't be changed until that finishes.")
        if row.status == "CANCELLED":
            raise jobs.JobError("This purchase order was cancelled; it can't be changed.")
        if row.status in ("SENT", "ACKNOWLEDGED"):
            raise jobs.JobError("This purchase order has been sent; it can no longer be changed.")
        if "lines" in changes and row.status != "DRAFT":
            # After approval the lines are fixed, except the customs details (HTS code, origin, unit, weight, certificate), which are often only known later.
            new_lines = _typed_lines(changes["lines"]) if isinstance(changes["lines"], list) else None
            old_lines = [ln for ln in (row.lines or []) if isinstance(ln, dict)]
            core = ("qty", "item", "description", "unit_cost", "amount", "revision")
            if row.status != "APPROVED" or new_lines is None or len(new_lines) != len(old_lines) or any(
                    any(a.get(k) != b.get(k) for k in core) for a, b in zip(old_lines, new_lines)):
                raise jobs.JobError("The lines can only change while the purchase order is a draft, before it is approved (only the customs details can be added later).")
            row.lines = new_lines
            changes = {k: v for k, v in changes.items() if k != "lines"}
        if "lines" in changes:
            if row.status != "DRAFT":
                raise jobs.JobError("The lines can only change while the purchase order is a draft, before it is approved.")
            if not isinstance(changes["lines"], list) or len(changes["lines"]) > 100:
                raise jobs.JobError("Lines must be a list (at most 100).")
            row.lines = _typed_lines(changes["lines"])
        if "vendor_email" in changes and row.status != "DRAFT" and user.get("role") not in ("ADMIN", "MANAGER"):
            raise jobs.JobError("Only a manager can change where an approved purchase order is sent.")
        for k in ("terms", "ship_via", "good_thru"):
            if k in changes:
                setattr(row, k, re.sub(r"[\x00-\x1f\x7f]+", " ", str(changes[k] or "")).strip()[:256] or None)
        if "currency" in changes:
            row.currency = _currency(changes["currency"])
        if "incoterm" in changes:
            term = re.sub(r"[^A-Za-z0-9 ]+", "", str(changes["incoterm"] or "")).strip().upper()[:16]
            if term and term not in _INCOTERMS:
                raise jobs.JobError("The Incoterm must be one of: " + ", ".join(sorted(_INCOTERMS)) + " (or left blank).")
            row.incoterm = term or None
        if "incoterm_place" in changes:
            row.incoterm_place = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(changes["incoterm_place"] or "")).split())[:64] or None
        if "vendor_email" in changes:
            row.vendor_email = _one_email(changes["vendor_email"]) or None
        db.commit()
        return _as_dict(row)


def _ascii_digits(s: str) -> str:
    """Fullwidth and Arabic-Indic digits written as plain 0-9, so "５０１２３" is 50123."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and unicodedata.digit(c, None) is not None else c for c in s)


def _used_numbers() -> set:
    """Every number already in use, as digit strings without leading zeros: a PO number typed on the vendor board ("PO-50124", "PO# 50124 (rev 2)",
    "050124"), kept on an order, or already a purchase order. Each value counts as a whole and by every run of digits in it. Built once per allocation."""
    from app.models.db_models import OrderDB, VendorJobDB

    with SessionLocal() as db:
        seen = [r[0] for r in db.query(PurchaseOrderDB.po_number).all()] + [r[0] for r in db.query(VendorJobDB.po_number).all()]
        seen += [r[0] for r in db.query(OrderDB.customer_po_number).all()]
        for (pos,) in db.query(OrderDB.purchase_orders).all():
            seen += list((pos or {}).values()) if isinstance(pos, dict) else []
    used = set()
    for v in seen:
        s = _ascii_digits(str(v or ""))
        for d in [re.sub(r"\D", "", s)] + re.findall(r"\d+", s):
            if d.lstrip("0"):
                used.add(d.lstrip("0"))
    return used


def _taken(number: str, used: Optional[set] = None) -> bool:
    want = re.sub(r"\D", "", _ascii_digits(str(number))).lstrip("0")
    return bool(want) and want in (used if used is not None else _used_numbers())


def _next_number() -> str:
    from app.services.sage_sdk_writer import SageSDKWriter

    used = _used_numbers()
    n = SageSDKWriter._next_number("PO")
    for _ in range(50):
        if not _taken(str(n), used):
            return n
        n = SageSDKWriter._next_number("PO")
    raise jobs.JobError("Every number tried was already in use. Check the vendor board and the PO number floor (PO_NUMBER_FLOOR).")


def _record_line(po_id: int, vendor: str, po_number: str, job: Dict[str, Any], user: Dict[str, Any]) -> None:
    """The chasing line for a numbered PO, pointing back at it. Made after the PO is saved, so a failure here leaves a numbered PO and no
    orphan line; the next board read links any line that carries the number."""
    from app.models.db_models import VendorJobDB
    from app.services.coordination import vendors

    try:
        prefix = f"{job['rfq']['number']}: " if job.get("rfq") else f"{job['ref']}: "
        line = vendors.create({"vendor": vendor, "description": prefix + (job.get("title") or ""), "po_number": po_number,
                               "ordered_on": notify_today().isoformat(), "status": "WAITING ON PI"}, user)
        with SessionLocal() as other:
            other.query(VendorJobDB).filter(VendorJobDB.id == line["id"]).update({VendorJobDB.purchase_order_id: po_id})
            other.commit()
    except Exception as exc:  # noqa: BLE001 - the PO itself is saved and numbered; only its chasing line is missing
        logger.exception(f"Could not record the vendor line for PO {po_number}: {exc}")


def _line_value(ln: Any) -> Optional[float]:
    """What one line is worth, counted the cautious way: the larger of its amount and quantity x unit cost, never below zero (a credit line does not
    offset another line). None when a price is written but cannot be read."""
    if not isinstance(ln, dict):
        return 0.0
    amount = order_documents.money(ln.get("amount"))[0] if ln.get("amount") not in (None, "") else None
    unit = order_documents.money(ln.get("unit_cost"))[0] if ln.get("unit_cost") not in (None, "") else None
    qty = order_documents.num(ln.get("quantity", ln.get("qty")))
    if (ln.get("amount") not in (None, "") and amount is None) or (ln.get("unit_cost") not in (None, "") and unit is None):
        return None
    worth = [v for v in (amount, unit * qty if unit is not None and qty is not None else None) if v is not None]
    if unit is not None and qty is None and amount is None:
        return None                                       # a unit cost with a quantity that is not a number: the line's worth is unknown
    return max(max(worth), 0.0) if worth else 0.0


def lines_total(lines: Any) -> float:
    """What the lines add up to, counted the cautious way (see _line_value). A line whose price cannot be read counts as zero here."""
    return sum(_line_value(ln) or 0.0 for ln in (lines if isinstance(lines, list) else []))


def check_lines_limit(lines: Any, user: Dict[str, Any]) -> None:
    """Above PO_APPROVAL_LIMIT only an administrator approves. 0 (the default) means no limit. With a limit set, a line whose price or quantity cannot
    be read is refused (its worth is unknown), whoever approves."""
    limit = float(getattr(settings, "PO_APPROVAL_LIMIT", 0.0) or 0.0)
    if limit <= 0:
        return
    for n, ln in enumerate(lines if isinstance(lines, list) else [], 1):
        if _line_value(ln) is None:
            raise jobs.JobError(f"Line {n}: the price or quantity cannot be read as a number, so the purchase order cannot be checked against the {limit:,.2f} limit. Fix the line first.")
    total = lines_total(lines)
    if limit > 0 and total <= 0 and user.get("role") != "ADMIN" and isinstance(lines, list) and lines:
        raise jobs.JobError("This purchase order has no prices yet, so it cannot be checked against the approval limit. Add the prices, or an administrator approves it.")
    if total > limit and user.get("role") != "ADMIN":
        raise jobs.JobError(f"This purchase order adds up to {total:,.2f}, over the {limit:,.2f} a manager can approve. An administrator approves it.")


def not_in_dollars(row: PurchaseOrderDB) -> Optional[str]:
    """The currency of a purchase order that is not in US dollars (an older CAD or CNY one), else None. The approval limit is a dollar figure and no exchange rate is applied to it."""
    cur = (effective_currency(row).get("currency") or "").strip().upper()
    return cur if cur and cur != "USD" else None


def _check_limit(row: PurchaseOrderDB, user: Dict[str, Any]) -> None:
    cur = not_in_dollars(row)
    if cur and user.get("role") != "ADMIN":
        raise jobs.JobError(f"This purchase order is in {cur}, not US dollars. The approval limit is in dollars and no exchange rate is applied, so only an administrator can approve a purchase order that is not in dollars.")
    check_lines_limit(row.lines, user)


def _same_person(a: Any, b: Any) -> bool:
    """The same mailbox, ignoring case and a +tag (boss+po@x.com is boss@x.com)."""
    def key(v: Any) -> str:
        local, _, domain = str(v or "").strip().lower().partition("@")
        return f"{local.split('+', 1)[0]}@{domain}"
    return bool(a and b) and key(a) == key(b)


def _approve_row(po_id: int, user: Dict[str, Any], job: Dict[str, Any]) -> Dict[str, Any]:
    """Numbers and approves one PO exactly once (callers hold the lock). A second call finds it done and returns it unchanged. If the database refuses
    the number (another PO already holds it), the next number is tried; if it still cannot be numbered the person is told, never left with a draft that
    looks approved."""
    for _attempt in range(6):
        with SessionLocal() as db:
            row = _row(db, po_id)
            if row.status == "CANCELLED":
                raise jobs.JobError("This purchase order was cancelled; it cannot be approved.")
            if row.status != "DRAFT" and row.po_number:
                return _as_dict(row)
            _check_limit(row, user)
            number = row.po_number or _next_number()
            row.po_number, row.status, row.approved_by, row.approved_at = number, "APPROVED", user.get("email"), datetime.now(timezone.utc)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                fresh = _row(db, po_id)
                if fresh.status != "DRAFT" and fresh.po_number:        # someone else approved it first: theirs stands
                    return _as_dict(fresh)
                continue                                               # the number was taken by another PO: ask for the next one
            vendor, out = row.vendor, _as_dict(row)
        audit_log("PO_APPROVED", "purchase_orders", str(number), actor_email=user.get("email", "system"), actor_role=str(user.get("role", "")),
                  detail=f"approved the purchase order to {vendor}, total {out.get('total')}"[:300])
        _record_line(po_id, vendor, number, job, user)
        return out
    raise jobs.JobError("This purchase order could not be given a number just now. Try again.")


def approve(po_id: int, user: Dict[str, Any], override_reason: str = "") -> Dict[str, Any]:
    """Refused until a manager has approved the design AND the customer's PO is in (a manager may go ahead without the customer's PO by giving a written reason: audited). Approving assigns the PO number, once."""
    if user.get("role") not in ("ADMIN", "MANAGER"):
        raise jobs.JobError("Only a manager can approve a purchase order.")
    with _lock:
        with SessionLocal() as db:
            row = _row(db, po_id)
            if row.status == "CANCELLED":
                raise jobs.JobError("This purchase order was cancelled; it cannot be approved.")
            job = jobs.get(row.job_id)
            if not job["design"]["approved_at"]:
                raise jobs.JobError(f"The design for {job['ref']} is not approved yet. A manager approves it on the job first.")
            if not (row.lines or []):
                raise jobs.JobError("This purchase order has no lines yet.")
            from app.services import job_checklist

            waived = False
            if row.status == "DRAFT" and job_checklist.gate_on() and not job_checklist.customer_po_in(job.get("done")):          # only a first approval can be an override: approving again changes and audits nothing
                import unicodedata

                reason = " ".join("".join(ch for ch in unicodedata.normalize("NFKC", str(override_reason or "")) if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in " \t").split())
                if len(reason) < 5:
                    raise jobs.JobError(f"The customer's PO for {job['ref']} is not in yet, and it comes before the vendor's PO. Ask the customer for it, or go ahead with a reason in writing (override_reason).")
                waived = True
        out = _approve_row(po_id, user, job)
        if waived:
            audit_log("PO_APPROVED_WITHOUT_CUSTOMER_PO", "purchase_orders", str(po_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{job['ref']}: {reason[:300]}")
        return out


def _vendor_address(vendor: str) -> str:
    """The vendor's address from the vendor list, when the list has it; blank otherwise (the real PO leaves it blank when unknown)."""
    try:
        from app.core.container import get_entity_matcher

        want = _norm(vendor)
        for rec in get_entity_matcher().vendors_cache.values():
            if want and want in (_norm(rec.get("vendor_name") or ""), _norm(rec.get("vendor_id") or "")):
                return str(rec.get("vendor_address") or "")
    except Exception:  # noqa: BLE001 - no address is not an error
        pass
    return ""


def pdf(po_id: int) -> bytes:
    """The PO as a PDF, always built from the saved record (what is previewed is what is sent). Blanks stay blank, as on Allied's own form."""
    with SessionLocal() as db:
        r = _row(db, po_id)
        return order_documents.vendor_po_pdf({
            "po_number": r.po_number or "", "vendor_name": r.vendor, "vendor_address": _vendor_address(r.vendor), "terms": r.terms or "",
            "incoterm": " ".join(x for x in (r.incoterm, r.incoterm_place) if x), "currency": effective_currency(r)["currency"] or "",
            "ship_via": r.ship_via or "", "good_thru": r.good_thru or "", "lines": r.lines or [],
            "date": r.approved_at.strftime("%m/%d/%y") if r.approved_at else ""})


def _shipping_paragraph() -> str:
    """Allied's own shipping-instructions wording when its template file exists; nothing at all until then (no placeholder ever reaches a vendor)."""
    from app.services import vendor_price_request

    tpl = vendor_price_request.shipping_template()
    return f"SHIPPING INSTRUCTIONS:\n{tpl['text']}\n\n" if tpl["present"] else ""


def _email_body(r: Any, po_number: Any, file_ids: Optional[List[int]] = None):
    """The vendor email's body, the ids of the files that go and the files, for this purchase order; and the outbound guard (nothing about the customer, no SO number, no Allied price goes to a vendor) is run on it."""
    from app.services import outbound_guard

    job = jobs.get(r.job_id)
    files = [f for f in job["design"]["files"] if (f["id"] in set(file_ids) if file_ids is not None else f.get("design"))]
    lines = "\n".join((f"  - {ln.get('qty') or ''} {ln.get('description') or ''}" + (f" (drawing revision {ln['revision']})" if ln.get("revision") else "")).replace("\n", " ")
                      for ln in (r.lines or []))
    ids = [f["id"] for f in files]
    drawings = " and the approved drawings" if ids else ""
    body = (f"Hello,\n\nPlease find Allied Welding Systems purchase order {po_number}{drawings} attached.\n\nItems:\n{lines}\n\n"
            "Please send us your proforma invoice with your lead time and freight"
            + (", and confirm you are working to the attached drawing revision" if ids else "") + ".\n\n"
            f"BLIND SHIPMENT: {order_documents.default_notes(r.vendor)[0]}\n\n" + _shipping_paragraph() + "Thank you,\nAllied Welding Systems")
    outbound_guard.enforce_po(body, [str(ln.get("description") or "") for ln in (r.lines or []) if isinstance(ln, dict)], r.job_id)
    return body, ids, files


def email_draft(po_id: int, user: Dict[str, Any], file_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Queues the vendor email (PO PDF + the job's design files) for a person to OK. Nothing is sent here. Asking again while that draft is
    still waiting returns it, so the vendor can never be queued the same PO twice. `file_ids` picks which of the job's files go (default: all)."""
    from app.models.db_models import AssistantActionDB
    from app.services import master_vendors, monday_events
    from app.services.coordination.autopilot import Intent, reviewers

    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status != "APPROVED":
            raise jobs.JobError("Approve the purchase order first; only an approved one can be emailed.")
        check = address_check(r)
        if check["vendor_email_mismatch"]:
            raise jobs.JobError(f"The address saved on this purchase order ({r.vendor_email}) is not the vendor list's address for {r.vendor} ({check['master_vendor_email']}). Nothing was queued: correct the purchase order or the vendor list first.")
        if r.vendor_email and master_vendors.plain_address(r.vendor_email) != r.vendor_email.strip():
            raise jobs.JobError(f"The address saved on this purchase order for {r.vendor} is not one plain email address, so nothing was queued. Correct it first.")
        if check["vendor_not_on_list"] and str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN"):
            raise jobs.JobError(f"The vendor list has no address for {r.vendor} (or the list cannot be read), so the address saved on this purchase order ({r.vendor_email}) is not confirmed. A manager must check it and queue the email. Nothing was queued.")
        if not r.vendor_email and check["master_vendor_email"]:
            r.vendor_email = check["master_vendor_email"]                                    # the vendor list has it: use it
        if not r.vendor_email:
            raise jobs.JobError(f"No email on file for {r.vendor}. Add it to the purchase order first.")
        if r.action_id:
            waiting = db.get(AssistantActionDB, r.action_id)
            if waiting is not None and waiting.status == "PENDING":
                return _as_dict(r)
        body, ids, files = _email_body(r, r.po_number, file_ids)
        shown = [{"name": f"PO_{r.po_number}.pdf", "size": None}] + [{"name": f["name"], "size": f["size"]} for f in files]
        why = [] if ids else ["No drawings are marked for the vendor on this job, so none are attached. Mark the design files first, or send without drawings."]
        key = f"vendor-po:{r.po_number}:{uuid.uuid4().hex[:6]}"
        monday_events._queue_drafts("vendor_po", [Intent("draft", key, f"Send purchase order {r.po_number} to {r.vendor}",
                                                         to=reviewers(user.get("email")), tool="send_vendor_po",
                                                         args={"to": r.vendor_email, "vendor_name": r.vendor, "po_number": r.po_number, "po_id": r.id,
                                                               "body": body, "attach_file_ids": ids,
                                                               "_attachments": shown, "_why": why, "_job_id": r.job_id})])
        r.action_id = uuid.uuid5(uuid.NAMESPACE_URL, f"allied-autopilot:{key}").hex
        db.commit()
        return _as_dict(r)


def _typed_lines(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        return order_documents.po_lines(lines, strict=True)
    except ValueError as exc:
        raise jobs.JobError(str(exc)) from exc


def by_number(po_number: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        r = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number == str(po_number)).first()
        return _as_dict(r) if r else None


def _send_age(r: PurchaseOrderDB) -> float:
    if not r.sent_at:
        return 0.0
    started = r.sent_at if r.sent_at.tzinfo else r.sent_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - started).total_seconds()


def begin_send(po_id: int) -> Any:
    """Claims an APPROVED, numbered PO for sending (-> SENDING) under the lock, then lets go of the lock for the network send. A PO already sent or
    being sent is refused. A SENDING claim older than ten minutes means the process died mid-send: nobody can tell from the app whether the vendor got
    it, so it is never sent again on a guess; a manager checks and settles it with resolve_send."""
    settle_from_ledger(po_id)                       # an interrupted send the ledger can settle is settled first (sent, or reopened)
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status in ("SENT", "ACKNOWLEDGED"):
            raise ValueError(f"Purchase order {r.po_number} has already been sent to the vendor.")
        if r.status == "SENDING":
            if _send_age(r) >= 600:
                raise ValueError(f"A send of purchase order {r.po_number} was interrupted and may have gone out. Check with the vendor, then a manager marks it sent or reopens it.")
            raise ValueError(f"Purchase order {r.po_number} is being sent right now.")
        if r.status != "APPROVED" or not r.po_number:
            raise ValueError("Only an approved, numbered purchase order can be sent.")
        r.status, r.sent_at = "SENDING", datetime.now(timezone.utc)
        db.commit()
        return r.sent_at.replace(tzinfo=None)                  # the claim's token: only this send may settle it


def finish_send(po_id: int, sent: bool, token: Any = None, by: str = "app") -> None:
    """Records the result: SENT only when the mail really went to the vendor; otherwise the PO is APPROVED again (so it can be sent when mail works)."""
    with _lock, SessionLocal() as db:
        r = db.get(PurchaseOrderDB, int(po_id))
        if r is not None and r.status == "SENDING" and token is not None and r.sent_at is not None and r.sent_at.replace(tzinfo=None) != token:
            if sent:      # a superseded send's mail DID reach the vendor: record it, so a failing newer send cannot reopen the PO for a third mail
                r.status, r.sent_at = "SENT", datetime.now(timezone.utc)
                db.commit()
                audit_log("PO_SEND_SETTLED", "purchase_orders", str(r.po_number), actor_email="system", detail="an older send went out after a reopen and a newer send began: marked sent, the vendor may have it twice")
            return                                            # otherwise a newer send holds the claim: its result is not ours to settle
        if r is not None and r.status == "SENDING":
            r.status, r.sent_at = ("SENT", datetime.now(timezone.utc)) if sent else ("APPROVED", None)
            db.commit()
            if sent:
                stage_monday_issue(r.id, by)
            if sent:
                from app.services import payments

                payments.fire(int(po_id), "PO_ISSUED")                      # the first payment (the deposit) becomes due once the PO has really gone to the vendor
        elif r is not None and sent and r.status == "APPROVED":          # a manager reopened it while the mail was still going: it did go, so it is SENT
            r.status, r.sent_at = "SENT", datetime.now(timezone.utc)
            db.commit()
            audit_log("PO_SEND_SETTLED", "purchase_orders", str(r.po_number), actor_email="system", detail="the mail went after the send was reopened: marked sent")


def stage_monday_issue(po_id: int, by: str = "app") -> Optional[int]:
    """When a PO goes out, stage ONE note for the job's monday item saying so (a person pushes it later). Nothing is sent to monday from here, and never while monday is read only: staging only
    saves the change in this app. A job with no linked monday item gets none. Money is never in the note. Returns the staged change number or None."""
    import logging

    from app.models.db_models import JobDB

    try:
        from app.services import monday_push

        with SessionLocal() as db:
            r = db.get(PurchaseOrderDB, int(po_id))
            job = db.get(JobDB, r.job_id) if r is not None and r.job_id else None
            if r is None or job is None or not (job.monday_board_id and job.monday_item_id) or not r.po_number:
                return None
            text = f"Purchase order {r.po_number} was issued to {r.vendor}."
            board, item, key = job.monday_board_id, job.monday_item_id, f"po-issued:{r.po_number}"
        return monday_push.stage("post_update", board, item, {"text": text}, f"PO {r.po_number} issued to {r.vendor}", key=key, source="purchase_orders", by=(by or "app"))
    except Exception as exc:  # noqa: BLE001 - a failed note must never undo or block a send
        logging.getLogger("allied_bridge").warning(f"Could not stage the monday note for PO {po_id} ({type(exc).__name__}).")
        return None


def settle_from_ledger(po_id: int) -> Optional[str]:
    """For a PO stuck in SENDING: the send ledger often knows. A mail it shows as really SENT makes the PO SENT; a mail it shows as FAILED, only drafted
    or redirected to the pilot inbox (and none still ATTEMPTING) reopens it as APPROVED. With nothing recorded, or a mail still ATTEMPTING, a
    manager must decide (None). Returns the new status when it settled."""
    from app.models.db_models import OutboundMailDB

    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status != "SENDING" or _send_age(r) < 600 or not r.po_number:
            return None
        since = (r.sent_at if r.sent_at.tzinfo else r.sent_at.replace(tzinfo=timezone.utc)) - timedelta(minutes=1)
        rows = [m for m in db.query(OutboundMailDB).filter(OutboundMailDB.category == "PURCHASE_ORDER", OutboundMailDB.reference == str(r.po_number)).all()
                if (m.created_at if m.created_at.tzinfo else m.created_at.replace(tzinfo=timezone.utc)) >= since]
        want = (r.vendor_email or "").strip().casefold()
        if any(m.status == "SENT" and not m.redirected and (not want or not m.to_addr or want in m.to_addr.casefold()) for m in rows):
            r.status = "SENT"
            detail = "the send ledger shows the mail went out: marked sent"
        elif rows and not any(m.status == "ATTEMPTING" for m in rows):
            r.status, r.sent_at = "APPROVED", None
            detail = "the send ledger shows the mail did not reach the vendor: reopened"
        else:
            return None
        db.commit()
        audit_log("PO_SEND_SETTLED", "purchase_orders", str(r.po_number), actor_email="system", detail=detail)
        return r.status


def _wind_down(po_id: int, po_number: Optional[str], draft_id: Optional[str]) -> None:
    """After a cancel: the vendor chasing line made for this PO is marked CANCELLED in the app (never on monday), so the chaser stops asking the vendor, and
    a vendor email still waiting in the review queue is cancelled too."""
    from app.models.db_models import AssistantActionDB, VendorJobDB

    try:
        with SessionLocal() as db:
            db.query(VendorJobDB).filter(VendorJobDB.purchase_order_id == po_id).update({VendorJobDB.status: "CANCELLED"}, synchronize_session=False)
            if draft_id:
                db.query(AssistantActionDB).filter(AssistantActionDB.id == draft_id, AssistantActionDB.status == "PENDING").update(
                    {AssistantActionDB.status: "CANCELLED"}, synchronize_session=False)
            db.commit()
    except Exception:  # noqa: BLE001 - the PO is cancelled either way; the chase line and the draft are tidied up on a best-effort basis
        logger.exception(f"Could not wind down the chase line or draft for PO {po_number}")


def cancel(po_id: int, reason: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """A manager cancels a purchase order (the customer cancelled, or it was raised by mistake), with a reason. Nothing is emailed: when the vendor
    already has it, the answer carries a warning to tell them. Never while it is being sent. Cancelling twice changes nothing."""
    if user.get("role") not in ("ADMIN", "MANAGER"):
        raise jobs.JobError("Only a manager can cancel a purchase order.")
    why = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(reason or "")).split())[:256]
    if len(why) < 3:
        raise jobs.JobError("Say why it is cancelled (a few words).")
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status == "CANCELLED":
            return _as_dict(r)
        if r.status == "SENDING":
            raise jobs.JobError("This purchase order is being sent right now. Wait for that to finish (or settle it) before cancelling.")
        was = r.status
        r.status, r.cancelled_at, r.cancel_reason = "CANCELLED", datetime.now(timezone.utc), why
        waiting_draft, r.action_id = r.action_id, None
        db.commit()
        _wind_down(r.id, r.po_number, waiting_draft)
        audit_log("PO_CANCELLED", "purchase_orders", str(r.po_number or r.id), actor_email=user.get("email", "system"), detail=f"was {was}: {why}"[:300])
        out = _as_dict(r)
    if was in ("SENT", "ACKNOWLEDGED"):
        out["warning"] = f"The vendor already has purchase order {out['po_number']}. Nothing was emailed: tell {out['vendor']} it is cancelled."
    return out


def stuck_sending() -> List[Dict[str, Any]]:
    """Purchase orders that have been SENDING for ten minutes or more: the send was interrupted and nobody can tell from the app if the vendor got it."""
    with SessionLocal() as db:
        return [{"id": r.id, "po_number": r.po_number, "vendor": r.vendor, "minutes": int(_send_age(r) // 60)}
                for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status == "SENDING").all() if _send_age(r) >= 600]


def alert_stuck_sends() -> int:
    """One alert per stuck purchase order per day to leadership (or the admin): check with the vendor, then a manager marks it sent or reopens it."""
    from app.services.coordination import notify

    n = 0
    for po in stuck_sending():
        if settle_from_ledger(po["id"]):                    # the ledger knew: nothing to ask a person
            continue
        try:
            notify.notify("po_send_stuck", f"po-send-stuck:{po['id']}:{notify_today().isoformat()}", f"Purchase order {po['po_number']} may not have reached {po['vendor']}",
                          f"The send of purchase order {po['po_number']} to {po['vendor']} stopped part-way {po['minutes']} minutes ago. Ask the vendor whether they got it, "
                          "then a manager marks it sent or reopens it on the purchase order. It is not sent again until then.",
                          severity="warning", include_leadership=True, link="/orders")
            n += 1
        except Exception:  # noqa: BLE001 - telling people is best effort
            logger.exception("Could not raise the stuck-send alert")
    return n


def resolve_send(po_id: int, sent: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    """A manager settles a PO whose send was interrupted: it did go (SENT) or it did not (APPROVED again, can be sent)."""
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status != "SENDING" or _send_age(r) < 600:
            raise jobs.JobError("Only a purchase order whose send was interrupted (more than ten minutes ago) needs settling.")
        r.status, r.sent_at = ("SENT", r.sent_at) if sent else ("APPROVED", None)
        db.commit()
        audit_log("PO_SEND_SETTLED", "purchase_orders", str(r.po_number), actor_email=user.get("email", "system"), detail="marked sent" if sent else "reopened")
        return _as_dict(r)


SENT_BY_HAND_HOW = ("email", "phone", "portal", "other")


def mark_sent_by_hand(po_id: int, how: Any, when: Any, note: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """"I already sent this purchase order myself" (own email, a call, the vendor's portal). Records who, how and when, moves an APPROVED purchase order to SENT, and starts the first payment (the deposit
    becomes due, as when the app's own email goes). Nothing is sent, and nothing reaches Sage or monday from here. A manager or administrator may do it for any PO; an operator only for a PO they made."""
    how_s = str(how or "").strip().lower()
    if how_s not in SENT_BY_HAND_HOW:
        raise jobs.JobError("Say how you sent it: " + ", ".join(SENT_BY_HAND_HOW) + ".")
    at = datetime.now(timezone.utc)
    if when not in (None, ""):
        try:
            day = date.fromisoformat(str(when)[:10])
        except ValueError:
            raise jobs.JobError("The date you sent it must be a real date, YYYY-MM-DD.")
        if day > datetime.now(timezone.utc).date() + timedelta(days=1):
            raise jobs.JobError("The date you sent it cannot be in the future.")
        at = datetime.combine(day, time(12, 0), tzinfo=timezone.utc)
    text = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(note or "")).split())[:300]
    who = str(user.get("email") or "unknown")
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN") and str(r.created_by or "").strip().lower() != who.strip().lower():
            raise PermissionError("Only a manager, or the person who made this purchase order, can record that it was sent by hand.")
        if r.status in ("SENT", "ACKNOWLEDGED") or r.status == "SENDING":
            raise jobs.JobError("This purchase order has already been sent (or is being sent), so it cannot be marked as sent again.")
        if r.status != "APPROVED":
            raise jobs.JobError("Only an approved purchase order can be marked as sent. Approve it first." if r.status == "DRAFT" else "A cancelled purchase order cannot be marked as sent.")
        marks = dict(r.revision_marks) if isinstance(r.revision_marks, dict) else {}
        marks["sent_by_hand"] = {"how": how_s, "when": at.date().isoformat(), "note": text, "by": who, "at": datetime.now(timezone.utc).isoformat()}
        r.revision_marks = marks
        r.status, r.sent_at = "SENT", at
        db.commit()
        audit_log("PO_SENT_BY_HAND", "purchase_orders", str(r.po_number), actor_email=who, actor_role=user.get("role", ""), detail=f"{how_s}, {at.date().isoformat()}" + (f": {text}" if text else ""))
        out = _as_dict(r)
    from app.services import payments

    payments.fire(int(po_id), "PO_ISSUED")                                    # the deposit (first payment) is due now that the vendor has the PO
    return out


def record_revision_ack(po_id: int, line: Any, revision: Any, by: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """Records which drawing revision the vendor said it is making for one line (1 is the first line). Only a sent purchase order has one to
    acknowledge. A different revision from the one sent is kept and shown as a mismatch; nothing is blocked."""
    clean = " ".join("".join(ch for ch in re.sub(r"[\x00-\x1f\x7f]+", " ", str(revision or "")) if unicodedata.category(ch) != "Cf").split())[:20]
    if not clean:
        raise jobs.JobError("Say which revision the vendor acknowledged.")
    who = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(by or "")).split())[:100] or user.get("email", "unknown")
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status not in ("SENT", "ACKNOWLEDGED"):
            raise jobs.JobError("Only a sent purchase order has a revision to acknowledge.")
        if isinstance(line, bool) or not isinstance(line, (int, str)) or not str(line).strip().isdigit() or not (1 <= int(line) <= len(r.lines or [])):
            raise jobs.JobError(f"Line must be a number from 1 to {len(r.lines or [])}.")
        marks = dict(r.revision_marks) if isinstance(r.revision_marks, dict) else {}
        acked = dict(marks.get("acked") or {})
        acked[str(int(line))] = {"revision": clean, "by": who, "at": datetime.now(timezone.utc).isoformat()}
        marks["acked"] = acked
        r.revision_marks = marks
        db.commit()
        audit_log("PO_REVISION_ACK", "purchase_orders", str(r.po_number), actor_email=user.get("email", "system"), detail=f"line {int(line)}: vendor acknowledged revision {clean}")
        return _as_dict(r)


def set_customs(po_id: int, body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """Customs details (tariff number, origin, unit, net kg, certificate) by line number, and the Incoterm and its place, on a purchase order that
    is already approved or even sent, without resending its lines. The core of a line (quantity, item, price, revision) is never touched here."""
    if not isinstance(body, dict):
        raise jobs.JobError("Send the customs details as an object.")
    with _lock, SessionLocal() as db:
        r = _row(db, po_id)
        if r.status in ("SENDING", "CANCELLED"):
            raise jobs.JobError("This purchase order is " + ("being sent right now." if r.status == "SENDING" else "cancelled.") + " Customs details can't change now.")
        incoming = body.get("lines")
        if incoming is not None:
            if not isinstance(incoming, list) or len(incoming) > 100:
                raise jobs.JobError("Lines must be a list (at most 100).")
            lines = [dict(ln) if isinstance(ln, dict) else ln for ln in (r.lines or [])]
            for item in incoming:
                if not isinstance(item, dict) or isinstance(item.get("line"), bool) or not str(item.get("line", "")).strip().isdigit() \
                        or not (1 <= int(item["line"]) <= len(lines)) or not isinstance(lines[int(item["line"]) - 1], dict):
                    raise jobs.JobError(f"Each entry needs a line number from 1 to {len(lines)}.")
                n = int(item["line"]) - 1
                typed = order_documents.po_lines([{**{k: item[k] for k in _CUSTOMS_KEYS if k in item}, "quantity": 1, "description": "x"}])[0]
                for key in _CUSTOMS_KEYS:
                    if key not in item:
                        continue                      # not mentioned: left as it is
                    if key in typed:
                        lines[n][key] = typed[key]
                    elif item[key] in (None, "", False, 0):
                        lines[n].pop(key, None)      # blank clears it
                    else:
                        raise jobs.JobError(f"Line {n + 1}: '{key}' is not valid" + (" (a tariff number like 7318.15.20)." if key == "hts_code" else "."))
            _label = {"hts_code": "tariff code", "origin": "country of origin", "uom": "unit", "net_kg": "net weight (kg)", "cert_required": "certificate required"}
            _show = lambda v: "blank" if v in (None, "") else str(v)
            changed = [f"line {i + 1} {_label.get(k, k)}: {_show((r.lines[i] or {}).get(k))} -> {_show(lines[i].get(k))}" for i in range(len(lines))
                       if isinstance(lines[i], dict) and i < len(r.lines or []) and isinstance(r.lines[i], dict)
                       for k in _CUSTOMS_KEYS if (r.lines[i] or {}).get(k) != lines[i].get(k)]
            r.lines = lines
        else:
            changed = []
        if "incoterm" in body:
            term = re.sub(r"[^A-Za-z0-9 ]+", "", str(body["incoterm"] or "")).strip().upper()[:16]
            if term and term not in _INCOTERMS:
                raise jobs.JobError("The Incoterm must be one of: " + ", ".join(sorted(_INCOTERMS)) + " (or left blank).")
            r.incoterm = term or None
        if "incoterm_place" in body:
            r.incoterm_place = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", str(body["incoterm_place"] or "")).split())[:64] or None
        if r.status in ("SENT", "ACKNOWLEDGED"):          # the vendor's copy still has the old details: say so until someone resends or settles it
            marks = dict(r.revision_marks) if isinstance(r.revision_marks, dict) else {}
            marks["customs_after_send"] = datetime.now(timezone.utc).isoformat()
            r.revision_marks = marks
        db.commit()
        audit_log("PO_CUSTOMS_EDIT", "purchase_orders", str(r.po_number), actor_email=user.get("email", "system"), detail=("customs details changed: " + "; ".join(changed))[:900] if changed else "customs details changed")
        return _as_dict(r)


def acknowledge(po_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        r = _row(db, po_id)
        if r.status != "SENT":
            raise jobs.JobError("Only a sent purchase order can be marked acknowledged.")
        r.status = "ACKNOWLEDGED"
        db.commit()
        return _as_dict(r)


def number_for_rfq(rfq_number: str, vendor: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """For a PO drafted straight from an RFQ: this job's PO for the vendor, numbered and approved now (once). Refused unless the design is
    approved. Returns {"po_number", "id"}."""
    if user.get("role") not in ("ADMIN", "MANAGER"):
        raise jobs.JobError("Only a manager can approve a purchase order.")
    j = jobs.from_rfq(rfq_number, user)
    if not j["design"]["approved_at"]:
        raise jobs.JobError(f"The design for {j['ref']} is not approved yet. A manager approves it on the job first.")
    with _lock:
        po = find_for_vendor(j["id"], vendor) or create(j["id"], vendor, user)
        out = po if (po["po_number"] and po["status"] != "DRAFT") else _approve_row(po["id"], user, j)
    return {"po_number": str(out["po_number"]), "id": out["id"], "status": out["status"]}


def attachments(file_ids: List[Any], strict: bool = False) -> List[Dict[str, Any]]:
    """The files to attach. With strict=True a file that was removed (or can no longer be read) stops the send with a plain message, instead of
    the vendor receiving an email that quietly lacks its drawing."""
    out = []
    from app.services import redaction

    for fid in file_ids or []:
        blocked = redaction.vendor_block(fid)                                  # the customer-redaction firewall: only a verified redacted (or attested) copy goes to a vendor
        if blocked:
            raise ValueError(blocked)
        try:
            path, name, mime = item_files.open_file(int(fid))
            out.append({"filename": name, "content": path.read_bytes(), "mime": mime})
        except (LookupError, ValueError, TypeError, OSError):
            if strict:
                raise ValueError("A drawing on this email was removed or can no longer be read. Put it back, or take it off the draft, then send again.")
    return out


def design_file_ids(rfq_number: str) -> set:
    """The ids of the design-marked files on an RFQ: the only files a vendor may be sent."""
    return {f["id"] for f in item_files.listing("rfq", rfq_number) if f.get("design")}


def link_vendor_lines() -> int:
    """Points each vendor line that carries a PO number at the purchase order record with that number. Returns how many were linked."""
    from app.models.db_models import VendorJobDB

    n = 0
    with SessionLocal() as db:
        by_number = {str(r.po_number): r.id for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number.isnot(None)).all()}
        for line in db.query(VendorJobDB).filter(VendorJobDB.purchase_order_id.is_(None), VendorJobDB.po_number.isnot(None)).all():
            pid = by_number.get(str(line.po_number))
            if pid:
                line.purchase_order_id = pid
                n += 1
        db.commit()
    return n


def unified(q: str = "", vendor: str = "", status: str = "", staff: bool = True) -> List[Dict[str, Any]]:
    """Every purchase order once, whichever place first recorded it: the PO table, the board's vendor lines and the orders' own lists are merged
    by PO number. One row per PO, so a PO is never shown twice. The sales order number is internal: only staff see it."""
    from app.models.db_models import JobDB, OrderDB, VendorJobDB

    rows: Dict[str, Dict[str, Any]] = {}

    def row(po: str, vend: str) -> Dict[str, Any]:
        return rows.setdefault(str(po), {"po_number": str(po), "vendor": vend, "status": None, "board_status": None, "job": None, "purchase_order_id": None,
                                         "vendor_line_id": None, "sales_order_number": None, "promised_on": None, "shipped_on": None, "sources": []})

    with SessionLocal() as db:
        jobs_by_id = {j.id: j.ref for j in db.query(JobDB).all()}
        for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number.isnot(None)).all():
            r = row(p.po_number, p.vendor)
            r.update(vendor=p.vendor, status=p.status, job=jobs_by_id.get(p.job_id), purchase_order_id=p.id, send_queued=bool(send_queued(p)),
                     status_word=("Waiting to send" if send_queued(p) else status_words.word("po", p.status)))
            r["sources"].append("purchase order")
        for v in db.query(VendorJobDB).filter(VendorJobDB.po_number.isnot(None)).all():
            r = row(v.po_number, v.vendor)
            r.update(vendor_line_id=v.id, board_status=v.status, promised_on=v.promised_on, shipped_on=v.shipped_on)
            r["status"] = r["status"] or v.status
            r["sources"].append("vendor line")
        for o in db.query(OrderDB).all():
            for code, po in (o.purchase_orders or {}).items():
                r = row(po, code)
                r["status"] = r["status"] or o.status
                if staff:
                    r["sales_order_number"] = o.sales_order_number
                r["sources"].append("order")
    out = list(rows.values())
    t = (q or "").casefold()
    if t:
        out = [r for r in out if t in " ".join(str(r.get(k) or "") for k in ("po_number", "vendor", "job", "sales_order_number")).casefold()]
    if vendor:
        out = [r for r in out if vendor.casefold() in str(r["vendor"]).casefold()]
    if status:
        out = [r for r in out if status.casefold() in f"{r['status'] or ''} {r['board_status'] or ''}".casefold()]
    out.sort(key=lambda r: (-int(r["po_number"]) if r["po_number"].isdigit() else 0, r["po_number"]))
    return out


def _validate_vendor_address(po_id: int, to: Any) -> str:
    """Check an address a manager typed for this PO's vendor WITHOUT saving or changing anything, and return it clean. One plain address; not Allied's (any subdomain); not an accounts or billing address; not a
    customer's, a customer contact's, a quote contact's or anyone at a customer's company (same domain, parent or sub domain, free mail compared by mailbox only); not another vendor's; and when this vendor
    already has a different listed address, that one wins (a change is a vendor-list edit). Raises JobError with a plain sentence."""
    from app.models.db_models import RfqDB
    from app.services import contact_book, master_vendors, quote_ai, vendor_list_add

    if not isinstance(to, str):
        raise jobs.JobError("Give the vendor's email as one plain address (name@company.com).")
    if any(label.startswith("xn--") for label in to.casefold().rpartition("@")[2].split(".")):
        raise jobs.JobError("That address uses an encoded (punycode) domain name, which can hide who it really is. Type the plain address.")
    with SessionLocal() as db:
        vendor = _row(db, po_id).vendor
        rfq_contacts = {contact_book.mailbox(r[0]) for r in db.query(RfqDB.contact_email).filter(RfqDB.contact_email.isnot(None)).limit(20000)}
    try:
        n, e = vendor_list_add._clean(vendor, to)
        vendor_list_add._not_a_customer(n, e)
    except vendor_list_add.VendorAddError as exc:
        raise jobs.JobError(str(exc)) from exc
    mb = contact_book.mailbox(e)
    local, _, dom = mb.partition("@")
    if re.match(r"^(accounts?|ap|ar|billing|invoices?|payables?|finance|accounting)([._+-]|$)", local):
        raise jobs.JobError("That looks like an accounts or billing address. A purchase order goes to the vendor's order or sales desk.")
    customers = set(contact_book.customer_addresses()) | rfq_contacts
    cust_domains = {m.rsplit("@", 1)[-1] for m in customers if "@" in m} - quote_ai._FREE_MAIL
    if mb in customers or (dom not in quote_ai._FREE_MAIL and any(dom == d or dom.endswith("." + d) or d.endswith("." + dom) for d in cust_domains)):
        raise jobs.JobError("That address belongs to a customer (or to someone at a customer's company). A purchase order goes to the vendor, never to a customer.")
    if dom not in quote_ai._FREE_MAIL:
        from app.services.coordination import blind

        if any(k in quote_ai._skeleton(dom.rsplit(".", 1)[0]) for k in quote_ai._customer_keys(blind.customer_names())):
            raise jobs.JobError("That address is at a customer's company. A purchase order goes to the vendor, never to a customer.")
    listed = master_vendors.email_for(vendor)
    if listed and contact_book.mailbox(listed) != mb:
        raise jobs.JobError(f"{vendor} already has the address {listed} on the vendor list. Use that one, or change it on the vendor list first.")
    if not listed:
        mine = contact_book.norm(vendor)
        owners = [c for c in master_vendors.rows().values() if c.get("email") and contact_book.mailbox(c.get("email")) == mb and contact_book.norm(c.get("vendor_name") or "") != mine]
        if owners or any(mb == contact_book.mailbox(v.get("email")) for v in __import__("app.services.coordination.blind", fromlist=["x"])._matcher().vendors_cache.values() if v.get("email") and contact_book.norm(v.get("vendor_name") or "") != mine):
            raise jobs.JobError("That address already belongs to a different vendor. Check the address.")
    if dom not in quote_ai._FREE_MAIL:                                           # the company's domain belongs to another vendor: a different mailbox there is still that vendor's desk
        mine = contact_book.norm(vendor)
        others = [c for c in master_vendors.rows().values() if c.get("email") and contact_book.norm(c.get("vendor_name") or "") != mine]
        from app.services.coordination import blind

        others += [v for v in blind._matcher().vendors_cache.values() if v.get("email") and contact_book.norm(v.get("vendor_name") or "") != mine]
        if any((od := contact_book.mailbox(o.get("email")).rpartition("@")[2]) and od not in quote_ai._FREE_MAIL and (od == dom or od.endswith("." + dom) or dom.endswith("." + od)) for o in others):
            raise jobs.JobError("That address is at another vendor's company. Check the address.")
    return e


def _save_vendor_address(po_id: int, e: str, user: Dict[str, Any]) -> None:
    """The LAST step, after the address has been checked and the purchase order has passed its gates: save the address to the vendor list when the vendor has none (audited, same write as /vendor-list/add)
    and put it on this purchase order."""
    from app.services import master_vendors, vendor_list_add

    with SessionLocal() as db:
        vendor = _row(db, po_id).vendor
    try:
        if not master_vendors.email_for(vendor):
            vendor_list_add.add(vendor, e, user, True, vendor_list_add._version(vendor_list_add._clean(vendor, e)[0], e))
    except vendor_list_add.VendorAddError as exc:
        raise jobs.JobError(str(exc)) from exc
    with SessionLocal() as db:
        r = _row(db, po_id)
        if (r.vendor_email or "").strip().casefold() == e.strip().casefold():
            return                                                               # nothing changed: no second audit row for a replay
        r.vendor_email = e
        db.commit()
    audit_log(action="PO_VENDOR_EMAIL_SET", resource_type="PURCHASE_ORDER", resource_id=str(po_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{vendor} -> {e}"[:200])


def prefill(po_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    """What is remembered so nothing is typed twice: the vendor's email (this PO's own, else the one last used for this vendor, else the vendor list's), and for each line the price and quantity last paid
    to this vendor for the same item on an earlier order. Prices only for a manager or administrator."""
    from app.services import master_vendors

    money = str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
    with SessionLocal() as db:
        r = _row(db, po_id)
        vendor, own, lines = r.vendor, r.vendor_email, list(r.lines or [])
        past = (db.query(PurchaseOrderDB).filter(func.lower(PurchaseOrderDB.vendor) == vendor.casefold(), PurchaseOrderDB.id != po_id, PurchaseOrderDB.status != "CANCELLED")
                .order_by(PurchaseOrderDB.id.desc()).limit(50).all())
        past_view = [(p.po_number, p.vendor_email, p.sent_at or p.approved_at or p.created_at, list(p.lines or [])) for p in past]
    email, source = None, None
    if own:
        email, source = own, "this_purchase_order"
    else:
        last = next(((e, n) for n, e, _d, _l in past_view if e), None)
        if last:
            email, source = last[0], f"last_used_for_vendor (PO {last[1]})" if last[1] else "last_used_for_vendor"
        else:
            listed = master_vendors.email_for(vendor)
            if listed:
                email, source = listed, "vendor_list"
    out_lines = []
    for n, ln in enumerate(lines, 1):
        key = str(ln.get("item") or ln.get("description") or "").strip().casefold()
        hit = None
        for num, _e, when, pl in past_view:
            for q in pl:
                if key and str(q.get("item") or q.get("description") or "").strip().casefold() == key:
                    hit = (num, when, q)
                    break
            if hit:
                break
        row = {"line": n, "item": ln.get("item") or ln.get("description"), "last_po": hit[0] if hit else None, "last_date": hit[1].date().isoformat() if hit and hit[1] else None}
        if money and hit:
            row.update({"last_unit_cost": hit[2].get("unit_cost"), "last_qty": hit[2].get("qty")})
        out_lines.append(row)
    vrec = master_vendors.get(vendor)
    return {"po_id": po_id, "vendor": vendor, "vendor_id": (vrec or {}).get("vendor_id"), "vendor_email": email, "email_source": source, "lines": out_lines,
            "message": "Remembered from earlier orders; check it, then use it. Nothing was changed."}


def send_flow(po_id: int, user: Dict[str, Any], confirm: bool = False, action_id: Optional[str] = None, file_ids: Optional[List[int]] = None, approve_and_send: bool = False, override_reason: str = "", to: Any = None) -> Dict[str, Any]:
    """ONE action to send a purchase order. Without confirm it queues the vendor email (the usual guard and design-hold checks) and SHOWS it: to, subject, body, attachments, with the call that sends it.
    With confirm it sends that draft through the usual draft decision (the outbound guard runs again), marks the purchase order sent and returns the job's fresh next steps, so nothing still reads
    "Waiting for your OK". Only the person asked, nothing is sent without confirm."""
    from app.models.db_models import AssistantActionDB
    from app.services.assistant import agent

    if approve_and_send:
        with _po_lock(po_id):                                                    # replays and double clicks of the one click take turns: the second sees the first's result
            return _send_flow(po_id, user, confirm, action_id, file_ids, approve_and_send, override_reason, to)
    return _send_flow(po_id, user, confirm, action_id, file_ids, approve_and_send, override_reason, to)


_po_locks: Dict[int, Any] = {}
_po_locks_guard = threading.Lock()


def _po_lock(po_id: int) -> Any:
    with _po_locks_guard:
        return _po_locks.setdefault(int(po_id), threading.RLock())


def _send_flow(po_id: int, user: Dict[str, Any], confirm: bool, action_id: Optional[str], file_ids: Optional[List[int]], approve_and_send: bool, override_reason: str, to: Any) -> Dict[str, Any]:
    from app.models.db_models import AssistantActionDB
    from app.services.assistant import agent

    with SessionLocal() as db:
        r = _row(db, po_id)
        status, job_id = r.status, r.job_id
    is_manager = str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
    if approve_and_send and not is_manager:
        raise PermissionError("Only a manager can approve and send a purchase order in one step.")
    resolved = None
    if approve_and_send:                                                        # 1. EVERYTHING that can refuse is checked first, so a refused call leaves the purchase order exactly as it was
        if status == "CANCELLED":
            raise jobs.JobError("This purchase order was cancelled, so it cannot be approved or sent. Nothing was saved.")
        if status in ("SENT", "ACKNOWLEDGED", "SENDING"):
            out = get(po_id)                                                    # a replay of a send that already went: the same answer, nothing sent again, nothing written
            sending = out["status"] == "SENDING"
            return {"po_id": po_id, "sent": True, "outcome": "sending" if sending else "sent", "email_mode": None, "already_sent": True,
                    "facts": {"vendor": out["vendor"], "to": out.get("vendor_email"), "subject": None, "attachments": [], "po_number": out.get("po_number")},
                    "status": out["status"], "po": out, "next_steps": jobs.get(job_id, staff=True).get("next_steps") or [],
                    "message": "Already sent." if not sending else "Sending. Check again in a moment."}
        resolved = _validate_vendor_address(po_id, to) if to not in (None, "") else _remembered_address(po_id, user)
        _preflight_send(po_id, resolved)                                        # the outbound guard on the email it would send
    if status == "DRAFT" and is_manager:
        approve(po_id, user, override_reason if approve_and_send else "")      # 2. the gates (design, customer PO, limit, audited override): a refusal here leaves NOTHING saved
    elif status in ("SENT", "ACKNOWLEDGED", "SENDING"):
        raise jobs.JobError("This purchase order has already been sent.")
    elif status == "DRAFT":
        raise PermissionError("A manager has to approve this purchase order first.")
    try:
        if approve_and_send and resolved:
            if to not in (None, ""):
                _save_vendor_address(po_id, resolved, user)                     # 3. the address was typed ONCE: saved (vendor list + this PO), then used
            else:
                _set_po_email(po_id, resolved)                                  # the remembered address the row showed is the one that is used
        email_draft(po_id, user, file_ids)
    except Exception as exc:  # noqa: BLE001 - after the approval ANY failure (a transport error too) is told plainly and kept retryable, never a 500
        if not approve_and_send:
            raise
        _log_not_sent(po_id, exc)
        return _approved_not_sent(po_id, user, str(exc) or type(exc).__name__)
    with SessionLocal() as db:
        r = _row(db, po_id)
        aid = r.action_id
        row = db.get(AssistantActionDB, aid) if aid else None
        if row is None or row.status != "PENDING":
            raise jobs.JobError("There is no draft waiting for this purchase order.")
        args = dict(row.args or {})
        shown = {"to": args.get("to"), "subject": args.get("subject") or f"Purchase order {r.po_number} - Allied Welding Systems", "body": args.get("body"),
                 "attachments": [a.get("name") for a in (args.get("_attachments") or []) if isinstance(a, dict)], "po_number": r.po_number, "vendor": r.vendor}
        version = agent.draft_version(row)
    if approve_and_send:
        confirm, action_id = True, None                                         # one call: approve, queue, show and send this very draft (the outbound guard runs in decide)
    if not confirm:
        return {"po_id": po_id, "sent": False, "action_id": aid, "draft": shown, "version": version,
                "confirm": {"label": "Send the purchase order", "method": "POST", "path": f"/api/v1/purchase-orders/{po_id}/send", "body": {"action_id": aid, "confirm": True}},
                "message": "This is what the vendor will get. Nothing is sent until you confirm."}
    if action_id and action_id != aid:
        raise jobs.JobError("That draft is not the one waiting for this purchase order. Reload and look again.")
    try:
        agent.decide(aid, True, user, version, anyone_for_po=True)
    except Exception as exc:  # noqa: BLE001
        if not approve_and_send:
            raise
        _log_not_sent(po_id, exc)
        return _approved_not_sent(po_id, user, str(exc) or type(exc).__name__)
    out = get(po_id)
    note = None
    if out["status"] in ("SENT", "ACKNOWLEDGED"):
        outcome, message = "sent", "Sent."
        _set_queued(po_id, None)
    elif out["status"] == "SENDING":
        outcome, message = "sending", "Sending. Check again in a moment."
    else:
        try:
            note = agent.delivery_note()
        except Exception:  # noqa: BLE001
            pass
        outcome = "queued_email_off" if str(note or "").startswith("Draft only") else "not_sent"
        message = ("Queued, not sent: email is off here, so the message was only saved as a draft. The purchase order stays Approved until email is on and it is sent."
                   if outcome == "queued_email_off" else "It was not sent. The purchase order is still Approved: try again, or record that you sent it yourself.")
        _set_queued(po_id, {"at": datetime.now(timezone.utc).isoformat(), "by": user.get("email"), "reason": "email is off (draft only)" if outcome == "queued_email_off" else "the send did not go through"})
        out = get(po_id)
    steps = jobs.get(job_id, staff=True).get("next_steps") or []
    facts = {"vendor": shown["vendor"], "to": shown["to"], "subject": shown["subject"], "attachments": shown["attachments"], "po_number": shown["po_number"]}
    return {"po_id": po_id, "sent": outcome in ("sent", "sending"), "outcome": outcome, "email_mode": note, "facts": facts,
            "status": out["status"], "po": out, "next_steps": steps, "message": message}


def _remembered_address(po_id: int, user: Dict[str, Any]) -> str:
    """The address the Today row and the prefill show (this PO's, else the last one used for this vendor, else the vendor list's), checked with the same rules as a typed one. None at all is refused."""
    pre = prefill(po_id, user)
    if not pre.get("vendor_email"):
        raise jobs.JobError(f"No email on file for {pre.get('vendor')}. Type the vendor's email to approve and send. Nothing was approved.")
    return _validate_vendor_address(po_id, pre["vendor_email"])


def _preflight_send(po_id: int, email: str) -> None:
    """The refusals the email step would give, worked out BEFORE the purchase order is approved: the address check against the vendor list and the outbound guard on the email body (with a stand-in number)."""
    with SessionLocal() as db:
        r = _row(db, po_id)
        r_view = type("R", (), {"vendor": r.vendor, "vendor_email": email, "lines": r.lines, "job_id": r.job_id})()
    _email_body(r_view, "(number given on approval)")


def _set_po_email(po_id: int, email: str) -> None:
    with SessionLocal() as db:
        r = _row(db, po_id)
        if (r.vendor_email or "").strip().casefold() != email.strip().casefold():
            r.vendor_email = email
            db.commit()


def _log_not_sent(po_id: int, exc: BaseException) -> None:
    """A trace for an approved-not-sent purchase order: the PO id, the vendor, the kind of error and where it was raised. Never the message (it can hold an address), a body or a price."""
    import traceback

    from app.core.logging import logger

    try:
        with SessionLocal() as db:
            vendor = _row(db, po_id).vendor
    except Exception:  # noqa: BLE001
        vendor = "?"
    frames = traceback.extract_tb(exc.__traceback__)
    where = f"{frames[-1].filename.rsplit('/', 1)[-1].rsplit(chr(92), 1)[-1]}:{frames[-1].lineno}" if frames else "?"
    logger.error(f"Approved but not sent: purchase order id {po_id}, vendor {vendor}: {type(exc).__name__} at {where}")


def _approved_not_sent(po_id: int, user: Dict[str, Any], why: str) -> Dict[str, Any]:
    """The purchase order IS approved but the send step failed: say so plainly, keep it visible on Today as "Approved, not sent" with a Send action, and let it be retried."""
    why = " ".join(str(why or "the send did not go through").split())[:300]
    _set_queued(po_id, {"at": datetime.now(timezone.utc).isoformat(), "by": user.get("email"), "reason": why})
    out = get(po_id)
    steps = jobs.get(out["job_id"], staff=True).get("next_steps") or []
    return {"po_id": po_id, "sent": False, "outcome": "not_sent", "email_mode": None, "facts": {"vendor": out["vendor"], "to": out.get("vendor_email"), "subject": None, "attachments": [], "po_number": out.get("po_number")},
            "status": out["status"], "po": out, "next_steps": steps, "message": f"Approved but not sent: {why}",
            "retry": {"label": "Send it again", "method": "POST", "path": f"/api/v1/purchase-orders/{po_id}/send", "body": {"approve_and_send": True}}}


def _set_queued(po_id: int, value: Optional[Dict[str, Any]]) -> None:
    with _lock, SessionLocal() as db:
        r = db.get(PurchaseOrderDB, int(po_id))
        if r is None:
            return
        marks = dict(r.revision_marks) if isinstance(r.revision_marks, dict) else {}
        if value:
            marks["send_queued"] = value
        else:
            marks.pop("send_queued", None)
        r.revision_marks = marks or None
        db.commit()

def po_link(po_id: Any, po_number: Any = None, known: bool = False) -> str:
    """Where a purchase order record opens on the Orders page, in a form that can never be read as another PO: `ref=id-<id>` for a numbered one, `ref=draft-<id>` for a draft (no PO number yet). Pass the number
    when it is at hand (`known=True`); otherwise it is looked up. A vendor order with no PO record opens by number: `po_number_link`. The ONLY place a purchase order link is built."""
    if po_id is None:
        return "/orders?kind=po"
    if not known:
        try:
            with SessionLocal() as db:
                row = db.get(PurchaseOrderDB, int(po_id))
                po_number = row.po_number if row is not None else po_number
        except Exception:  # noqa: BLE001 - a link is still better than none
            pass
    return f"/orders?kind=po&ref={'draft-' if not str(po_number or '').strip() else 'id-'}{po_id}"


def po_number_link(po_number: Any) -> str:
    """A purchase order opened by its PO NUMBER only (`ref=po-<number>`), for a vendor order that has no PO record."""
    from urllib.parse import quote

    return f"/orders?kind=po&ref=po-{quote(str(po_number or '').strip(), safe='')}"


def po_bare_link(ref: Any) -> str:
    """A link for a reference a person typed (a hand-off): the old bare form, which the Orders page resolves by number first, then by record id (both shown when both exist)."""
    from urllib.parse import quote

    return f"/orders?kind=po&ref={quote(str(ref or '').strip(), safe='')}"
