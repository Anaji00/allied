"""Jobs: one record from the customer's RFQ to the shipment. It links what the app already keeps (RFQ, engineering thread, ball,
vendor POs, drafts, sales order, shipments) and works out the stage from what exists. Nothing here writes to monday or Sage."""

import re
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func

from app.core.clock import business_tz
from app.core.database import SessionLocal
from app.core import status_words
from app.core.logging import logger
from app.models.db_models import (AssistantActionDB, ItemFileDB, JobDocumentDB, ItemUpdateDB, JobDB, JobResearchDB, OrderDB, PurchaseOrderDB, RfqDB,
                                  ShipmentDB, VendorJobDB)
from app.services.coordination import ball, rfqs

_quote_lock = threading.RLock()      # one vendor quotation recorded at a time, so two clicks cannot make two
_so_lock = threading.RLock()        # making a sales order for a job, and tying orders to jobs, never run twice at once
_job_lock = threading.RLock()       # creating a job and generating its next JOB-YYYY-NNNN ref are one step
OPTIONAL_STAGES = ("RESEARCH", "ENGINEERING")      # steps a job can honestly go without
STAGES = ["RFQ", "RESEARCH", "ENGINEERING", "DESIGN_APPROVED", "VENDOR_QUOTE", "CUSTOMER_QUOTED", "CUSTOMER_ORDERED", "PO_ISSUED", "SO_CREATED", "SHIPPED", "CLOSED"]


class JobError(ValueError):
    pass


def _iso(at: Optional[datetime]) -> Optional[str]:
    return at.isoformat() if at else None


def _next_ref(db) -> str:
    year = datetime.now(timezone.utc).year
    n = db.query(JobDB).filter(JobDB.ref.like(f"JOB-{year}-%")).count() + 1
    while db.query(JobDB).filter(JobDB.ref == f"JOB-{year}-{n:04d}").first():
        n += 1
    return f"JOB-{year}-{n:04d}"


def from_rfq(rfq: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """The job for an RFQ; made once, then the same one is returned."""
    r = rfqs.get(rfq)
    with _job_lock, SessionLocal() as db:
        row = db.query(JobDB).filter(JobDB.rfq_id == r["id"]).first()
        if row is None:
            row = JobDB(ref=_next_ref(db), title=r.get("subject") or r["number"], customer=r.get("customer"), rfq_id=r["id"],
                        created_by=user.get("email", "system"))
            db.add(row)
            db.commit()
            db.refresh(row)
            made = True
        else:
            made = False
        jid = row.id
    if made:
        _claim_request(r, user)                                                    # the person who made the job owns the request: it leaves "nobody owns it yet" and its new/acknowledge alerts are resolved
    return get(jid)


def _claim_request(r: Dict[str, Any], user: Dict[str, Any]) -> None:
    """Whoever makes the job from a request takes it over only when it was nobody's (or already theirs), and then its new/acknowledge alerts are resolved. When ANOTHER person owns it, its alerts stay open
    and that owner is told who made a job from their request."""
    me = (user.get("email") or "").strip().casefold()
    owner = (r.get("owner_email") or "").strip().casefold()
    try:
        from app.services.coordination import notify as _alerts

        if me and "@" in me and (not owner or owner == me):
            if not owner:
                rfqs.update(r["id"], {"owner_email": me}, user)
            _alerts.resolve([f"rfq-new:{r['id']}:", f"rfq-ack:{r['id']}:"])
        elif owner and "@" in owner:
            _alerts.notify("job_from_your_request", f"job-from-request:{r['id']}", f"A job was made from your request {r['number']}",
                           f"{user.get('name') or user.get('email') or 'A manager'} made a job from {r['number']}, which you own. Its alerts are still open for you.", to=[owner], link=f"/rfqs?id={r['id']}")
    except Exception as exc:  # noqa: BLE001 - the job is made either way
        logger.warning(f"Could not settle the request for the new job: {type(exc).__name__}")


def from_rfq_preview(rfq: Any) -> Dict[str, Any]:
    """What making the job for this request would do, WITHOUT making it: the job that already exists (then nothing is made), or what will be created. A version ties the confirm to this preview."""
    import hashlib

    r = rfqs.get(rfq)
    with SessionLocal() as db:
        row = db.query(JobDB).filter(JobDB.rfq_id == r["id"]).first()
        have = row.ref if row else None
    contact, status = str(r.get("contact_email") or ""), str(r.get("status") or "")
    will = {"title": r.get("subject") or r["number"], "customer": r.get("customer"), "request": r["number"], "sales_order": None, "purchase_orders": 0, "note": "A job is made from this request. No sales order and no purchase order is made."}
    version = hashlib.sha256(f"{r['id']}|{will['title']}|{will['customer']}|{have}|{contact}|{status}".encode()).hexdigest()[:12]
    out = {"preview": True, "exists": bool(have), "job_ref": have, "will_create": None if have else will, "version": version}
    out["confirm"] = (None if have else {"label": "Make the job", "method": "POST", "path": f"/api/v1/jobs/from-rfq/{r['id']}", "body": {"confirm": True, "version": version}})
    out["message"] = f"{r['number']} already has the job {have}." if have else f"This makes a job for {r['number']}. Nothing is made until you confirm."
    return out


def from_rfq_confirmed(rfq: Any, version: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """Makes the job only for the preview the person saw (same version); once only (an existing job is simply returned)."""
    pre = from_rfq_preview(rfq)
    if pre["exists"]:
        return get(pre["job_ref"])
    if str(version or "") != pre["version"]:
        raise JobError("The request changed since you looked. Preview again before making the job.")
    return from_rfq(rfq, user)


def _find(db, job: Any) -> JobDB:
    text = str(job)
    if not text.isascii():                                                       # a Unicode digit (Arabic-Indic and so on) is never a job number: int() would accept it
        raise LookupError(f"No job {job}.")
    row = db.get(JobDB, int(text)) if text.isdigit() and len(text) < 10 else db.query(JobDB).filter(JobDB.ref == text.strip().upper()).first()
    if row is None:
        raise LookupError(f"No job {job}.")
    return row


def link_order(job: Any, sales_order_number: str) -> None:
    with SessionLocal() as db:
        row = _find(db, job)
        row.sales_order_number = str(sales_order_number)
        db.commit()


def approve_design(job: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """A manager's sign-off on the engineers' design. A PO cannot be approved or sent before it."""
    if user.get("role") not in ("ADMIN", "MANAGER"):
        raise JobError("Only a manager can approve a design.")
    with SessionLocal() as db:
        row = _find(db, job)
        if row.design_approved_at is None:
            row.design_approved_by = user.get("email")
            row.design_approved_at = datetime.now(timezone.utc)
            db.commit()
            first = True
        else:
            first = False
        jid, ref = row.id, row.ref
    if first:
        from app.core.audit import audit_log

        audit_log("DESIGN_APPROVED", "jobs", str(ref), actor_email=user.get("email", "system"), actor_role=str(user.get("role", "")), detail="approved the design")
    return get(jid)


def approval_candidates() -> List[Dict[str, Any]]:
    """Jobs that may be waiting for a design approval, found WITHOUT working out every job: the design is not approved and the vendor's price is in (a vendor_quote document). Only those few are
    worked out in full (their next steps decide), so Today does not cost a job's worth of work for every job in the database."""
    with SessionLocal() as db:
        ids = [i for (i,) in db.query(JobDocumentDB.job_id).filter(JobDocumentDB.kind == "vendor_quote").distinct()]
        rows = db.query(JobDB).filter(JobDB.id.in_(ids), JobDB.retired_at.is_(None), JobDB.design_approved_at.is_(None)).order_by(JobDB.id.desc()).limit(100).all() if ids else []
        db.expunge_all()
    out = [_view(r, full=False) for r in rows]
    return [j for j in out if any(n.get("key") == "approve_design" for n in j.get("next_steps", []))]


def ordering_facts(job_ids: List[int]) -> Dict[int, Dict[str, bool]]:
    """For many jobs at once, with a few queries and no per-job work: is the design approved, has the customer ordered (a customer PO document, a sales order number or a won request: the same evidence the stage uses)."""
    ids = sorted({int(i) for i in job_ids if i is not None})
    if not ids:
        return {}
    with SessionLocal() as db:
        rows = db.query(JobDB.id, JobDB.design_approved_at, JobDB.sales_order_number, JobDB.rfq_id).filter(JobDB.id.in_(ids)).all()
        po_docs = {i for (i,) in db.query(JobDocumentDB.job_id).filter(JobDocumentDB.job_id.in_(ids), JobDocumentDB.kind == "customer_po").distinct()}
        rfq_ids = [r[3] for r in rows if r[3]]
        won = {i for (i,) in db.query(RfqDB.id).filter(RfqDB.id.in_(rfq_ids), RfqDB.status == "WON")} if rfq_ids else set()
    return {r[0]: {"design_approved": bool(r[1]), "customer_ordered": r[0] in po_docs or bool(r[2]) or (r[3] in won if r[3] else False)} for r in rows}


def design_approved(job_id: int) -> bool:
    with SessionLocal() as db:
        row = db.get(JobDB, job_id)
        return bool(row and row.design_approved_at)


def _po_revisions(r: PurchaseOrderDB) -> List[Dict[str, Any]]:
    from app.services.coordination import purchase_orders    # imported here: that module imports this one

    return purchase_orders.revision_view(r)


def _self_approved(r: PurchaseOrderDB) -> bool:
    """The same person drafted and approved this PO, with time between the two. A PO that one action both drafts and approves (numbered straight from an
    RFQ) is not flagged, because there was no separate drafting step to look over."""
    from app.services.coordination import purchase_orders

    if not purchase_orders._same_person(r.approved_by, r.created_by) or not (r.approved_at and r.created_at):
        return False
    made, ok = r.created_at, r.approved_at
    made = made if made.tzinfo else made.replace(tzinfo=timezone.utc)
    ok = ok if ok.tzinfo else ok.replace(tzinfo=timezone.utc)
    return (ok - made).total_seconds() >= 60


def _action_facts() -> List[Dict[str, Any]]:
    """The newest 1000 drafts (the system's and the ones people queued) as plain facts, read ONCE per screen build and shared by every job's view (read only: do not change them)."""
    from app.core import memo

    def load() -> List[Dict[str, Any]]:
        from app.services.assistant import agent as _agent
        from app.services.coordination import workdays as _wd

        out: List[Dict[str, Any]] = []
        with SessionLocal() as db:
            for a in db.query(AssistantActionDB).filter((AssistantActionDB.user_role == "AUTOPILOT") | (AssistantActionDB.tool == "send_email")).order_by(AssistantActionDB.created_at.desc()).limit(1000):
                args = a.args or {}
                live = a.status != "PENDING" or _wd.as_utc(a.created_at) >= _wd.now() - _agent._ttl(a)      # a draft past its time is no longer in the inbox: not "waiting" here either
                out.append({"id": a.id, "status": a.status, "summary": a.summary, "args": args, "org": args.get("_origin") if isinstance(args.get("_origin"), dict) else {}, "live": live})
        return out

    return memo.kept("jobs.action_facts", load, readonly=True)


def _parts(row: JobDB) -> Dict[str, Any]:
    from app.services.coordination import purchase_orders

    with SessionLocal() as db:
        rfq = db.get(RfqDB, row.rfq_id) if row.rfq_id else None
        rfq_d = {"id": rfq.id, "number": rfq.number, "status": rfq.status} if rfq else None
        pos = [{"id": r.id, "po_number": r.po_number, "vendor": r.vendor, "status": r.status, "status_word": ("Waiting to send" if purchase_orders.send_queued(r) else status_words.word("po", r.status)), "pdf_url": f"/api/v1/purchase-orders/{r.id}/pdf",
                "incoterm": r.incoterm, "send_queued": bool(purchase_orders.send_queued(r)), "revision_mismatch": [x["line"] for x in _po_revisions(r) if x["mismatch"]],
                "lines_missing_overseas": sum(1 for ln in (r.lines or []) if isinstance(ln, dict) and (not ln.get("hts_code") or not ln.get("origin"))),
                "cert_lines": sum(1 for ln in (r.lines or []) if isinstance(ln, dict) and ln.get("cert_required")),
                "line_count": sum(1 for ln in (r.lines or []) if isinstance(ln, dict)), "approved_by_creator": _self_approved(r), "sent_at": r.sent_at.isoformat() if r.sent_at else None}
               for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == row.id).order_by(PurchaseOrderDB.id)]
        if rfq:
            for j in db.query(VendorJobDB).filter(VendorJobDB.description.like(f"{rfq.number}:%")).all():
                if j.purchase_order_id is None and not any(str(p["po_number"]) == str(j.po_number) for p in pos):
                    pos.append({"id": None, "po_number": j.po_number, "vendor": j.vendor, "status": j.status})
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == row.sales_order_number).first() if row.sales_order_number else None
        order_status, order_ref = (order.status, order.customer_po_number) if order else (None, None)
        if order:
            for vendor, po in (order.purchase_orders or {}).items():
                if not any(str(p["po_number"]) == str(po) for p in pos):
                    pos.append({"id": None, "po_number": str(po), "vendor": vendor, "status": order.status})
        ships = []
        for po in pos:
            for s in db.query(ShipmentDB).filter(ShipmentDB.reference == f"PO {po['po_number']}").all():
                ships.append({"id": s.id, "reference": s.reference, "mode": s.mode, "forwarder": s.forwarder, "status": s.status, "eta": s.eta_current or s.eta_original})
        thread = rfq is not None and db.query(ItemUpdateDB).filter(ItemUpdateDB.item_type == "rfq", ItemUpdateDB.item_ref == rfq.number).count() > 0
        drafts = []
        for a in _action_facts():                                         # the system's drafts AND the ones a person queued (take-and-reply, a snippet, a chase) for this job or its RFQ
            args, org = a["args"], a["org"]
            if (rfq is not None and args.get("_rfq_id") == rfq.id) or (rfq is not None and args.get("rfq_number") == rfq.number) or args.get("_job_id") == row.id                         or (rfq is not None and org.get("kind") == "rfq" and str(org.get("ref")) == str(rfq.number)) or (org.get("kind") == "job" and str(org.get("ref")) == str(row.ref)):
                drafts.append({"id": a["id"], "kind": args.get("_play") or (args.get("_origin") or {}).get("kind") or "email", "status": a["status"] if a["live"] else "EXPIRED", "summary": a["summary"],
                               "to": args.get("to"), "subject": args.get("subject"), "audience": args.get("_audience")})
        research = [{"id": n.id, "title": n.title, "url": n.url, "note": n.note, "source": n.source, "at": _iso(n.created_at)}
                    for n in db.query(JobResearchDB).filter(JobResearchDB.job_id == row.id).order_by(JobResearchDB.id)]
        design_files = [{"id": f.id, "name": f.filename, "size": f.size, "design": bool(f.design), "at": _iso(f.created_at), "url": f"/api/v1/files/{f.id}"}
                        for f in db.query(ItemFileDB).filter(ItemFileDB.item_type == "rfq", ItemFileDB.item_ref == rfq.number,
                                                             ItemFileDB.deleted_at.is_(None)).order_by(ItemFileDB.id)] if rfq else []
        doc_rows = db.query(JobDocumentDB.kind, JobDocumentDB.fields, JobDocumentDB.confirmed_by, JobDocumentDB.source_name).filter(JobDocumentDB.job_id == row.id).order_by(JobDocumentDB.id).all()
        docs = [(k, dict(f or {})) for k, f, _c, _s in doc_rows]
        checked = [(k, dict(f or {})) for k, f, c, s in doc_rows if c or s == "entered by hand"]        # read by OCR and not yet checked by a person: not used for warnings
        printed = {f["sales_order_number"] for k, f in docs if k == "allied_so" and f.get("sales_order_number")}
        so_confirmed = bool(printed) and db.query(OrderDB).filter(OrderDB.sales_order_number.in_(printed)).count() > 0
    return {"rfq": rfq_d, "purchase_orders": pos, "shipments": ships, "thread": thread, "drafts": drafts, "research": research, "docs": docs, "checked": checked, "so_confirmed": so_confirmed,
            "design_files": design_files, "order_status": order_status, "order_ref": order_ref}


def _stage(row: JobDB, p: Dict[str, Any]) -> Tuple[str, List[str]]:
    """What is done, worked out from what exists: records in the app and the documents in the job's packets. A stage is done when its evidence
    is there; the current stage is the furthest done. Nothing is assumed from a blank."""
    kinds = {k for k, _ in p["docs"]}
    so_in_docs = bool(p.get("so_confirmed"))              # a printed number counts only when it is a real order: a misread digit proves nothing
    rfq_status = (p["rfq"] or {}).get("status") or ""
    numbered = any(po.get("po_number") for po in p["purchase_orders"] if po.get("status") != "CANCELLED" and not po.get("send_queued"))          # a purchase order that was only queued (email off) has not been issued
    pos_live = [po for po in p["purchase_orders"] if po.get("status") != "CANCELLED"]
    queued_only = any(po.get("send_queued") for po in pos_live) and not any(po.get("status") in ("SENT", "ACKNOWLEDGED") for po in pos_live)      # approved and queued, nothing has gone to a vendor
    ok = {
        "RFQ": bool(p["rfq"] or row.sales_order_number or kinds),
        "RESEARCH": bool(p["research"]),
        "ENGINEERING": bool(p["thread"] or row.design_approved_at or "drawing_notes" in kinds),
        "DESIGN_APPROVED": bool(row.design_approved_at),
        "VENDOR_QUOTE": "vendor_quote" in kinds,
        "CUSTOMER_QUOTED": "allied_quote" in kinds or rfq_status in ("QUOTE_SENT", "WON"),
        "CUSTOMER_ORDERED": "customer_po" in kinds or bool(row.sales_order_number) or rfq_status == "WON",
        "PO_ISSUED": numbered or ("allied_po" in kinds and not queued_only),          # the PO paper exists once it is approved, but it is "issued" only when it has gone out
        "SO_CREATED": bool(row.sales_order_number) or so_in_docs,
        "SHIPPED": bool(p["shipments"]) or str(p["order_status"] or "").upper() == "SHIPPED",
        "CLOSED": bool(row.closed_at),
    }
    done = [s for s in STAGES if ok[s]]
    return (done[-1] if done else "RFQ"), done


def stage_history(row: JobDB, p: Dict[str, Any], done: List[str]) -> List[Dict[str, Any]]:
    """Every stage with when it was reached and by whom, read from the records and documents that prove it (never typed in), and the plain
    reason the first unfinished stage is stuck, when something says why. A stage with no dated evidence has entered_at null."""
    kinds_at: Dict[str, Tuple[Optional[datetime], Optional[str]]] = {}
    when: Dict[str, Tuple[Optional[datetime], Optional[str]]] = {}
    with SessionLocal() as db:
        for kind, at, by in (db.query(JobDocumentDB.kind, JobDocumentDB.created_at, JobDocumentDB.created_by)
                             .filter(JobDocumentDB.job_id == row.id).order_by(JobDocumentDB.created_at, JobDocumentDB.id)):
            kinds_at.setdefault(kind, (at, by))          # the earliest document of each kind, with the person who made THAT one
        rfq = db.get(RfqDB, row.rfq_id) if row.rfq_id else None
        when["RFQ"] = (rfq.received_at if rfq else row.created_at, row.created_by)
        r = db.query(JobResearchDB.created_at, JobResearchDB.created_by).filter(JobResearchDB.job_id == row.id).order_by(JobResearchDB.created_at, JobResearchDB.id).first()
        when["RESEARCH"] = (r[0], r[1]) if r and r[0] else (None, None)
        if rfq is not None:
            u = db.query(ItemUpdateDB).filter(ItemUpdateDB.item_type == "rfq", ItemUpdateDB.item_ref == rfq.number).order_by(ItemUpdateDB.id).first()
            when["ENGINEERING"] = (u.created_at, u.author_email) if u else (None, None)
        when["DESIGN_APPROVED"] = (row.design_approved_at, row.design_approved_by)
        when["VENDOR_QUOTE"] = kinds_at.get("vendor_quote", (None, None))
        quoted = kinds_at.get("allied_quote", (None, None))
        when["CUSTOMER_QUOTED"] = quoted if quoted[0] else ((rfq.quoted_at, None) if rfq is not None and rfq.quoted_at else (None, None))
        when["CUSTOMER_ORDERED"] = kinds_at.get("customer_po", (None, None))
        issued = db.query(PurchaseOrderDB.approved_at, PurchaseOrderDB.approved_by).filter(
            PurchaseOrderDB.job_id == row.id, PurchaseOrderDB.status != "CANCELLED", PurchaseOrderDB.po_number.isnot(None),
            PurchaseOrderDB.approved_at.isnot(None)).order_by(PurchaseOrderDB.approved_at, PurchaseOrderDB.id).first()
        when["PO_ISSUED"] = (issued[0], issued[1]) if issued and issued[0] else kinds_at.get("allied_po", (None, None))
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == row.sales_order_number).first() if row.sales_order_number else None
        when["SO_CREATED"] = (order.created_at, order.created_by) if order else kinds_at.get("allied_so", (None, None))
        refs = [f"PO {po['po_number']}" for po in p["purchase_orders"] if po.get("po_number")]
        ship = db.query(func.min(ShipmentDB.created_at)).filter(ShipmentDB.reference.in_(refs)).scalar() if refs else None
        when["SHIPPED"] = (ship, None)
        when["CLOSED"] = (row.closed_at, None)
    waiting_on = (ball.get("rfq", str(row.rfq_id)) or {}).get("ball_with") if row.rfq_id else None
    pending = [d for d in p["drafts"] if d["status"] == "PENDING"]
    draft_po = any(po.get("status") == "DRAFT" for po in p["purchase_orders"])
    d = set(done)
    reasons = {
        "VENDOR_QUOTE": "Waiting for the vendor's price." if waiting_on == "vendor" else None,
        "PO_ISSUED": ("Waiting to send the purchase order: it was queued, but email is off here, so nothing has gone to the vendor." if any(po.get("send_queued") for po in p["purchase_orders"]) else
                      "The design needs a manager's approval before a purchase order can be approved." if "VENDOR_QUOTE" in d and "DESIGN_APPROVED" not in d
                      else "The purchase order is drafted and waiting for approval." if draft_po and "DESIGN_APPROVED" in d else None),
        "SO_CREATED": "The customer's order is in, but the sales order has not been made." if "CUSTOMER_ORDERED" in d else None,
        "SHIPPED": "Made and waiting to ship." if "SO_CREATED" in d else None,
        "CUSTOMER_ORDERED": "Waiting for the customer's order." if "CUSTOMER_QUOTED" in d and waiting_on == "customer" else None,
    }
    first_open = next((st for st in STAGES if st not in d and st != "CLOSED"), None)
    out = []
    for st in STAGES:
        at, by = when.get(st, (None, None))
        reason = None
        if st == first_open:
            reason = reasons.get(st) or (f"Waiting for {waiting_on}." if waiting_on and waiting_on not in ("us", "") else None)
        later_done = any(x in d for x in STAGES[STAGES.index(st) + 1:] if x != "CLOSED")
        queued = st == "PO_ISSUED" and st not in d and any(po.get("send_queued") for po in p["purchase_orders"])
        out.append({"stage": st, "stage_word": "Waiting to send the purchase order" if queued else status_words.word("job_stage", st), "done": st in d,
                    "skipped": bool(st not in d and later_done and st in OPTIONAL_STAGES),                      # only a step that may be left out can be "skipped"; others are just not recorded
                    "not_recorded": bool(st not in d and later_done and st not in OPTIONAL_STAGES), "entered_at": _iso(at) if st in d or at else None, "by": by if (st in d or at) else None, "blocked_reason": reason})
    return out


def _deposit_waiting(job_id: int) -> List[Dict[str, Any]]:
    """"Record the deposit payment", waiting on us, for each purchase order whose first payment is due and not yet paid. `amount_due` and `currency` are for roles that may see money (the job routes remove them below a manager)."""
    from app.models.db_models import PaymentScheduleDB, PaymentTrancheDB, PurchaseOrderDB

    out: List[Dict[str, Any]] = []
    try:
        with SessionLocal() as db:
            for sch in db.query(PaymentScheduleDB).filter(PaymentScheduleDB.job_id == job_id, PaymentScheduleDB.status == "ACTIVE"):
                t = db.query(PaymentTrancheDB).filter(PaymentTrancheDB.schedule_id == sch.id).order_by(PaymentTrancheDB.seq).first()
                po = db.get(PurchaseOrderDB, sch.po_id) if sch.po_id else None
                if t is None or t.status != "DUE" or po is None or po.status == "CANCELLED":
                    continue
                out.append({"what": f"Record the deposit payment{' for PO ' + str(po.po_number) if po.po_number else ''}", "who": "us", "since": _iso(t.triggered_at),
                            "kind": "record_deposit", "po_id": po.id, "tranche_id": t.id, "amount_due": float(t.amount), "currency": po.currency})
    except Exception:  # noqa: BLE001 - the job opens even if payments cannot be read
        return []
    return out


def sections_for(stage: str) -> Dict[str, bool]:
    """Which parts of a job a screen should show at this stage. At the quote-request stage (a request with no design, price or order yet) there are no vendor orders and no forwarder to show;
    vendor orders appear once a price is being asked for, the forwarder once a purchase order is out. The data is never removed, only flagged."""
    at = STAGES.index(stage) if stage in STAGES else 0
    return {"vendor_orders": at >= STAGES.index("DESIGN_APPROVED"), "forwarder": at >= STAGES.index("PO_ISSUED"), "ask_vendors": at < STAGES.index("CUSTOMER_ORDERED")}


def _next_steps(row: JobDB, p: Dict[str, Any], done: List[str]) -> List[Dict[str, str]]:
    """What a person would do next on this job, in plain words, from what is and is not there (at most three)."""
    d = set(done)
    if any(isinstance(x, dict) and x.get("send_queued") for x in p.get("purchase_orders") or []):
        d.add("PO_ISSUED")                                    # the purchase order is made and approved; only the sending waits: the steps are about sending, not about asking or approving again
    out: List[Dict[str, str]] = []
    if "VENDOR_QUOTE" not in d and "PO_ISSUED" not in d and "SO_CREATED" not in d and "CUSTOMER_ORDERED" not in d:      # asking for a price is for the quote stages: once the customer has ordered it only gets in the way
        out.append({"key": "ask_vendor", "text": ("The design is approved: ask the vendor for a price." if "DESIGN_APPROVED" in d else "Draft the CAD drawings and ask the vendor for a price.")})
    if "VENDOR_QUOTE" in d and "PO_ISSUED" not in d:
        empty = any(isinstance(x, dict) and x.get("status") == "DRAFT" and not x.get("line_count") for x in p.get("purchase_orders") or [])
        out.append({"key": "approve_design" if "DESIGN_APPROVED" not in d else ("add_po_lines" if empty else "approve_po"),
                    "text": ("The vendor's price is in. When you agree it, approve the design, then the purchase order." if "DESIGN_APPROVED" not in d
                             else "The vendor's price is in and the design is approved, but the purchase order has no lines yet: add the lines, then approve it." if empty
                             else "The vendor's price is in and the design is approved: approve the purchase order.")})
    if any(isinstance(x, dict) and x.get("status") == "APPROVED" and x.get("id") for x in p.get("purchase_orders") or []):
        if any(isinstance(x, dict) and x.get("status") == "APPROVED" and x.get("send_queued") for x in p.get("purchase_orders") or []):
            out.append({"key": "waiting_to_send", "text": "Waiting to send: you already confirmed, but email is off here, so nothing has gone to the vendor yet."})
        else:
            out.append({"key": "send_po", "text": "The purchase order is approved. Send it to the vendor: you will see the email first."})
        out.append({"key": "mark_po_sent", "text": "The purchase order is approved but not sent. Send it, or record that you already sent it yourself."})
    if any(isinstance(x, dict) and x.get("status") in ("SENT", "ACKNOWLEDGED") for x in p.get("purchase_orders") or []) and "SHIPPED" not in d:
        out.append({"key": "order_info_sheet", "text": "The purchase order is sent: make the Sales Order Information sheet."})
    if "CUSTOMER_ORDERED" in d and "SO_CREATED" not in d:
        out.append({"key": "make_sales_order", "text": "The customer's order is in: make the sales order."})
    if "SO_CREATED" in d and "SHIPPED" not in d:
        out.append({"key": "ship", "text": "The order is made and waiting to ship."})
    return out[:3]


def _checklist(row: JobDB, p: Dict[str, Any], done: List[str]) -> List[Dict[str, Any]]:
    from app.services import job_checklist

    try:
        return job_checklist.build(row, p, done)
    except Exception:  # noqa: BLE001 - the job page works without the checklist
        logger.warning("Could not build the job checklist", exc_info=True)
        return []


def _amount(fields: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
    from app.services import order_documents

    n, cur = order_documents.money(fields.get("total")) if fields.get("total") else (None, None)
    if not fields.get("currency") and re.search("[¥￥]", str(fields.get("total") or "")):
        cur = "?"                                              # a yen sign fits yen and yuan: never compared
    return n, (fields.get("currency") or cur)


def _cur(c: Optional[str], default: Optional[str] = None) -> Optional[str]:
    """A currency as a code. Nothing printed: `default`. A symbol that fits many currencies (the yen sign) or odd text: "?" (unknown, never compared)."""
    if not c:
        return default
    t = str(c).strip().upper()
    return {"$": "USD", "US$": "USD", "RMB": "CNY"}.get(t, t if re.fullmatch(r"[A-Z]{3}", t) else "?")


def job_checks(p: Dict[str, Any], today: Optional[Any] = None) -> List[Dict[str, str]]:
    """Things worth a second look, worked out from the job's CHECKED documents (confirmed by a person, or entered by hand). Only printed or entered
    facts are compared; a missing figure or an unstated vendor currency means no check, never a guess. Allied sells in USD unless a quote says
    otherwise. Each check is {key, level: warn|info, text}; none blocks anything."""
    from zoneinfo import ZoneInfo

    from app.config import settings
    from app.services.coordination import packets

    today = today or datetime.now(business_tz()).date()
    docs = []
    for entry in (p.get("checked") if "checked" in p else p.get("docs")) or []:       # odd shapes (None, strings, non-dict facts) are skipped, never raised on
        try:
            k, f = entry
        except (TypeError, ValueError):
            continue
        if isinstance(f, dict):
            docs.append((k, f))
    out: List[Dict[str, str]] = []
    vq = [f for k, f in docs if k == "vendor_quote"]
    aq = [f for k, f in docs if k == "allied_quote"]
    cp = [f for k, f in docs if k == "customer_po"]
    pos = [po for po in p.get("purchase_orders") or [] if isinstance(po, dict) and po.get("po_number") and po.get("status") != "CANCELLED"]
    ships = [sh for sh in p.get("shipments") or [] if isinstance(sh, dict)]
    for kind, label, over in (("vendor_quote", "vendor", bool(pos)), ("allied_quote", "Allied", bool(cp))):
        if over:
            continue                                         # the PO is out (or the customer has ordered): an old quote's date no longer matters
        mine_docs = [f for k, f in docs if k == kind]
        latest: Dict[str, Dict[str, Any]] = {}
        for _i, f in sorted(enumerate(mine_docs), key=lambda t: (packets.iso_date(str(t[1].get("date") or "")) or "9999-12-31", t[0])):      # an undated quote is the latest one (scan order breaks ties)
            latest[canon_vendor(f.get("vendor") or "") if kind == "vendor_quote" else ""] = f          # only the newest quote of each vendor can still run out
        for f in latest.values():
            raw = str(f.get("valid_until") or "")
            iso = packets.iso_date(raw)
            if not iso:
                if raw.strip():
                    out.append({"key": f"{kind}_date_unread", "level": "info", "text": f"The {label} quotation's valid-until date \"{raw.strip()[:30]}\" could not be read as a date (month/day/year or 2026-01-31). Check it on the page."})
                continue
            m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\s*", raw)
            if m and int(m.group(1)) <= 12 and int(m.group(2)) <= 12 and m.group(1) != m.group(2):
                out.append({"key": f"{kind}_date_unclear", "level": "info",
                            "text": f"The {label} quotation's valid-until date {raw.strip()} was read as month/day ({iso}); it could be day/month. Check it on the page."})
            if iso < today.isoformat():
                who = f" from {f['vendor']}" if f.get("vendor") else ""
                out.append({"key": f"{kind}_expired", "level": "warn", "text": f"The {label} quotation{who} ran out on {iso}. Ask for a fresh price before relying on it."})
            elif (datetime.fromisoformat(iso).date() - today).days <= 7:
                out.append({"key": f"{kind}_expiring", "level": "info", "text": f"The {label} quotation runs out on {iso}."})
    q_total, q_cur = next((_amount(f) for f in reversed(aq) if f.get("total")), (None, None))      # the newest quote
    c_total, c_cur = next((_amount(f) for f in reversed(cp) if f.get("total")), (None, None))
    q_cur, c_cur = _cur(q_cur, "USD"), _cur(c_cur, "USD")           # Allied sells in dollars unless a document says otherwise
    if q_total is not None and c_total is not None and q_cur == c_cur and q_cur != "?" and abs(q_total - c_total) >= 0.005:
        out.append({"key": "customer_po_differs", "level": "warn",
                    "text": f"The customer's order total ({c_total:,.2f}) is not the Allied quote total ({q_total:,.2f}). Tax or freight may explain it. Check before making the sales order."})
    sell, sell_cur = (c_total, c_cur) if c_total is not None else (q_total, q_cur)
    issued = {canon_vendor(po.get("vendor") or "") for po in pos}
    newest: Dict[str, Dict[str, Any]] = {}
    ordered = sorted(enumerate(vq), key=lambda p: (packets.iso_date(str(p[1].get("date") or "")) or "9999-12-31", p[0]))
    for _i, f in ordered:                                     # one price per vendor: the latest-dated quote replaces older ones (scan order breaks ties)
        if f.get("total"):
            newest[canon_vendor(f.get("vendor") or "")] = f
    issued = {v for v in issued if v}
    mine = [f for v, f in newest.items() if v in issued] if issued else list(newest.values())
    costs = [(n, _cur(c)) for n, c in (_amount(f) for f in mine) if n is not None]
    if issued and len(mine) < len(issued):
        costs = []                                            # an issued vendor has no price on file: nothing to compare, and the losing vendors' prices are not it
    if sell and costs:
        if any(c is None or c == "?" or c != sell_cur for _, c in costs) or sell_cur == "?":
            out.append({"key": "margin_currency", "level": "info", "text": "The vendor's price has no clear currency, or it differs from the customer's, so the margin was not checked."})
        else:
            cost = sum(n for n, _ in costs) if issued else min(n for n, _ in costs)
            pct = (sell - cost) / sell * 100
            floor = float(getattr(settings, "MIN_MARGIN_PCT", 0.0) or 0.0)
            if pct < max(floor, 0.0):
                what = f"Selling at {sell:,.2f} against a vendor price of {cost:,.2f} is a loss of {-pct:.1f}%." if pct < 0 else f"The margin is {pct:.1f}%, under the {floor:g}% you set."
                out.append({"key": "margin_low", "level": "warn", "text": what + " Check before approving the purchase order."})
    everything = [po for po in p.get("purchase_orders") or [] if isinstance(po, dict) and po.get("po_number")]
    if everything and all(po.get("status") == "CANCELLED" for po in everything):
        out.append({"key": "all_pos_cancelled", "level": "info", "text": "Every purchase order on this job was cancelled. Nothing is waiting on a vendor."})
    for po in pos:
        overseas = bool(po.get("incoterm"))                  # an Incoterm on the PO is what says the vendor is overseas
        if overseas and po.get("lines_missing_overseas"):
            out.append({"key": "overseas_details_missing", "level": "info",
                        "text": f"Purchase order {po.get('po_number')} is for an overseas vendor but some lines have no HTS code or country of origin yet. Customs will ask for them."})
        if po.get("revision_mismatch"):
            lines = ", ".join(str(n) for n in po["revision_mismatch"])
            out.append({"key": "revision_mismatch", "level": "warn",
                        "text": f"The vendor on purchase order {po.get('po_number')} acknowledged a different drawing revision from the one sent (line {lines}). Confirm which one they are making."})
        if po.get("approved_by_creator"):
            out.append({"key": "self_approved", "level": "warn",
                        "text": f"Purchase order {po.get('po_number')} was approved by the same person who drafted it. A second person should look it over."})
        if overseas:
            out.append({"key": "tariff_reminder", "level": "info", "text": f"Duty rates change. Confirm the duty on purchase order {po.get('po_number')} with your customs broker before it ships."})
        if str(po.get("status") or "").upper() in ("SENT", "ACKNOWLEDGED") and po.get("cert_lines"):
            out.append({"key": "certificate_expected", "level": "info",
                        "text": f"Purchase order {po.get('po_number')} asks for a certificate on some lines. Check it arrived before the job ships."})
    departed = any(str(sh.get("status") or "").upper() not in ("", "BOOKED", "CARGO_READY", "GATE_IN") for sh in ships)
    if departed or str(p.get("order_status") or "").upper() == "SHIPPED":      # the job reads as shipped (something has left, or the order says so): loose ends are info only
        for po in pos:
            if str(po.get("status") or "").upper() in ("APPROVED", "SENDING"):
                out.append({"key": "po_not_sent", "level": "info", "text": f"This job reads as shipped, but purchase order {po.get('po_number')} to {po.get('vendor') or 'the vendor'} was never marked sent."})
        for sh in ships:
            if str(sh.get("status") or "").upper() == "BOOKED":
                out.append({"key": "shipment_still_booked", "level": "info", "text": "This job reads as shipped, but a shipment is still only booked. Update its status when it leaves."})
    return out


def _reviewer_name() -> str:
    from app.core import memo

    return memo.kept("jobs.reviewer_name", _reviewer_name_now)


def _reviewer_name_now() -> str:
    """Who a waiting draft waits on, by name (the first reviewer), never the word "reviewer" and never an email address."""
    try:
        from app.services import staff_names
        from app.services.coordination import notify
        from app.services.coordination.autopilot import reviewers

        people = reviewers()
        first = people[0] if people else ""
        name = (notify.contacts().get(first.lower()) or {}).get("name") or staff_names.name_of(first)
        if "@" in str(name or ""):
            name = ""
        if not name:
            return staff_names.who_to_ask()
        return name + (f" and {len(people) - 1} more" if len(people) > 1 else "")
    except Exception:  # noqa: BLE001 - a name is a nicety
        return "a manager"


def _po_chip(p: Dict[str, Any]) -> Optional[str]:
    """The words for the job's purchase order chip, from the same fields as the waiting bar (queued or sent), so a chip never says "issued" while the bar says "waiting to send"."""
    pos = [po for po in p["purchase_orders"] if isinstance(po, dict) and po.get("status") != "CANCELLED"]
    if not pos:
        return None
    if any(po.get("send_queued") for po in pos) and not any(po.get("status") in ("SENT", "ACKNOWLEDGED") for po in pos):
        return "Waiting to send"
    if any(po.get("status") in ("SENT", "ACKNOWLEDGED") for po in pos):
        return "Purchase order issued"
    if any(po.get("status") == "APPROVED" for po in pos):
        return "Approved, not sent yet"
    return "Purchase order drafted"


def _view(row: JobDB, full: bool = True, staff: bool = True) -> Dict[str, Any]:
    p = _parts(row)
    stage, done = _stage(row, p)
    b = ball.get("rfq", str(row.rfq_id)) if row.rfq_id else None
    waiting = [{"what": d["summary"], "who": _reviewer_name(), "action_id": d["id"]} for d in p["drafts"] if d["status"] == "PENDING"]
    if b and b.get("ball_with"):
        waiting.append({"what": b.get("note") or "waiting", "who": b.get("ball_with"), "since": b.get("since")})
    waiting += _deposit_waiting(row.id)
    for po in p["purchase_orders"]:
        if isinstance(po, dict) and po.get("send_queued"):
            waiting.append({"what": f"Waiting to send the purchase order to {po.get('vendor')}: queued, but email is off here, so nothing has gone to the vendor", "who": "us", "kind": "send_po", "po_id": po.get("id")})
    waiting_line = " · ".join(f"Waiting on {w['who']}: {str(w['what']).splitlines()[0][:140]}" for w in waiting[:3] if w.get("who") and w.get("what")) or None       # one plain line, apart from any stage's own text
    out = {"id": row.id, "ref": row.ref, "title": row.title, "customer": row.customer, "stage": stage, "stage_word": status_words.word("job_stage", stage), "po_chip": _po_chip(p), "done": done, "waiting": waiting, "waiting_line": waiting_line,
           "next_steps": _next_steps(row, p, done), "checklist": _checklist(row, p, done) if staff else None, "checks": job_checks(p), "show": sections_for(stage),
           "ball": b, "updated_at": _iso(row.closed_at or row.design_approved_at or row.created_at)}
    if full:
        if staff:                                                                  # the route the goods take is for staff, like the sales order number beside it
            out.update(fulfilment_path(row.id))
        out["stages"] = stage_history(row, p, done)
        if staff:
            try:
                out["suggested_vendors"] = suggested_vendors(row, p)
            except Exception as exc:  # noqa: BLE001 - a suggestion is a help, never a reason to lose the job
                logger.warning(f"Suggested vendors unavailable: {type(exc).__name__}")
                out["suggested_vendors"] = []
        so = ({"number": row.sales_order_number if staff else None, "customer_reference": p["order_ref"]}
              if row.sales_order_number else None)      # our own sales order number is internal: staff see it, nobody else
        out.update({"rfq": p["rfq"], "research": p["research"], "thread": {"entity": "rfq", "id": row.rfq_id} if row.rfq_id else None,
                    "design": {"approved_by": row.design_approved_by, "approved_at": _iso(row.design_approved_at), "files": p["design_files"]},
                    "purchase_orders": p["purchase_orders"], "sales_order": so, "shipments": p["shipments"], "drafts": p["drafts"],
                    "documents": _documents(row.id, staff)})
    return out


_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = {"the", "and", "for", "with", "per", "each", "pcs", "piece", "pieces", "plate", "plates"} - {"plate", "plates"}


def suggested_vendors(row: JobDB, p: Optional[Dict[str, Any]] = None, limit: int = 5) -> List[Dict[str, Any]]:
    """Vendors that were used on this customer's earlier jobs, the ones for similar parts first: [{vendor, email, why}], no prices. The address comes from the vendor list (else a saved vendor contact);
    none is guessed. For staff only. A person still chooses: nothing is asked or sent from here."""
    from app.services import contact_book, master_vendors
    from app.models.db_models import VendorContactDB

    key = contact_book.norm(row.customer)
    if not key:
        return []
    mine = set(_WORD.findall(" ".join([str(row.title or "")] + [str(i.get("description") or "") for i in ((p or {}).get("rfq") or {}).get("items", [])]).casefold())) - _STOP
    seen_here = {contact_book.norm(po.get("vendor")) for po in ((p or {}).get("purchase_orders") or []) if isinstance(po, dict)}
    found: Dict[str, Dict[str, Any]] = {}
    with SessionLocal() as db:
        others = [j for j in db.query(JobDB).filter(JobDB.id != row.id, JobDB.retired_at.is_(None)).order_by(JobDB.id.desc()).limit(400) if contact_book.norm(j.customer) == key][:15]
        for j in others:
            words = set(_WORD.findall(str(j.title or "").casefold())) - _STOP
            for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == j.id, PurchaseOrderDB.status != "CANCELLED"):
                vend = (po.vendor or "").strip()
                if not vend or master_vendors.is_internal(vend):
                    continue
                pw = words | {w for ln in (po.lines or []) if isinstance(ln, dict) for w in _WORD.findall(str(ln.get("description") or "").casefold())} - _STOP
                similar = sorted(mine & pw)
                rec = found.setdefault(contact_book.norm(vend), {"vendor": vend, "jobs": [], "similar": set(), "n": 0})
                rec["n"] += 1
                rec["similar"] |= set(similar)
                if len(rec["jobs"]) < 3:
                    rec["jobs"].append(j.ref)
        contacts = {contact_book.norm(c.company): c.email for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(5000)}
    out = []
    for k, rec in sorted(found.items(), key=lambda kv: (-len(kv[1]["similar"]), -kv[1]["n"], kv[1]["vendor"].casefold())):
        if k in seen_here:
            continue                                                                  # already on this job
        email = master_vendors.email_for(rec["vendor"]) or contacts.get(k) or None
        why = f"Used on {rec['n']} earlier job(s) for this customer ({', '.join(rec['jobs'])})" + (f"; similar parts: {', '.join(sorted(rec['similar'])[:4])}" if rec["similar"] else "") + "."
        out.append({"vendor": rec["vendor"], "email": email, "why": why})
        if len(out) >= limit:
            break
    return out


def _documents(job_id: int, staff: bool) -> Dict[str, Any]:
    from app.services.coordination import packets

    docs = packets.for_job(job_id, staff)
    return {"items": docs, "found": packets.found(docs)}


def fulfilment_path(job_id: int) -> Dict[str, Any]:
    """{fulfilment_path, fulfilment_path_note}: how this job's goods move, from the shipments already recorded for its purchase orders (a shipment is named for its vendor PO, "PO 1234", and carries its
    pipeline): US_OFFICE_PARCEL, US_MOUNTAIN_MOVERS or CN_FREIGHT_FORWARDER. null when no shipment has a pipeline yet, or when the shipments disagree (the note says so). Nothing is guessed."""
    from app.models.db_models import PurchaseOrderDB, ShipmentDB, ShipmentPipelineDB

    with SessionLocal() as db:
        refs = [f"PO {p.po_number}" for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job_id, PurchaseOrderDB.po_number.isnot(None), PurchaseOrderDB.status != "CANCELLED")]
        ids = [s.id for s in db.query(ShipmentDB).filter(ShipmentDB.reference.in_(refs))] if refs else []
        found = sorted({p.pipeline for p in db.query(ShipmentPipelineDB).filter(ShipmentPipelineDB.shipment_id.in_(ids))}) if ids else []
    if len(found) == 1:
        return {"fulfilment_path": found[0], "fulfilment_path_note": None}
    if len(found) > 1:
        return {"fulfilment_path": None, "fulfilment_path_note": "This job's shipments use different routes (" + ", ".join(found) + "), so none is shown as the one route."}
    return {"fulfilment_path": None, "fulfilment_path_note": None}


def get(job: Any, staff: bool = True) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _find(db, job)
        db.expunge(row)
    return _view(row, staff=staff)


def list_jobs(stage: str = "", owner: str = "", q: str = "", limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """Jobs, newest first. The text filter and the paging happen in the database; only the rows on the page are worked out in full, unless
    the stage or owner filter needs every row's state."""
    if stage and stage.upper() not in STAGES:
        raise JobError(f"Unknown stage '{stage[:24]}'. The stages are: {', '.join(STAGES)}.")
    with SessionLocal() as db:
        query = db.query(JobDB).filter(JobDB.retired_at.is_(None))
        if q:
            like = f"%{q.strip().casefold()}%"
            query = query.filter(func.lower(JobDB.ref + " " + JobDB.title + " " + func.coalesce(JobDB.customer, "")).like(like))
        if not stage and not owner:
            total = query.count()
            rows = query.order_by(JobDB.id.desc()).offset(offset).limit(limit).all()
            db.expunge_all()
            return {"items": [_view(r, full=False) for r in rows], "total": total}
        rows = query.order_by(JobDB.id.desc()).all()
        db.expunge_all()
    items = [_view(r, full=False) for r in rows]
    if stage:
        items = [i for i in items if i["stage"] == stage.upper()]
    if owner:
        items = [i for i in items if owner in ((i["ball"] or {}).get("owner"), (i["ball"] or {}).get("owner_email"))]
    return {"items": items[offset:offset + limit], "total": len(items)}


def add_research(job: Any, title: str, url: str, note: str, user: Dict[str, Any], source: str = "manual") -> Dict[str, Any]:
    title = (title or "").strip()[:500]
    if not title and not (note or "").strip():
        raise JobError("Give the research note a title or some text.")
    with SessionLocal() as db:
        row = _find(db, job)
        db.add(JobResearchDB(job_id=row.id, title=title, url=(url or "")[:1000] or None, note=(note or "")[:4000] or None, source=source,
                             created_by=user.get("email", "system")))
        db.commit()
        jid = row.id
    return get(jid)


def search_research(job: Any, query: str, user: Dict[str, Any], max_results: int = 5) -> Dict[str, Any]:
    """Scans the web for the query (free search) and saves the top results as research notes on the job."""
    from app.services import lead_agent

    query = (query or "").strip()
    if len(query) < 3:
        raise JobError("Say what to look up.")
    if not lead_agent.HAS_DDGS:
        raise JobError("Web search isn't installed on this server (it needs the duckduckgo-search package).")
    try:
        found = lead_agent.DDGS().text(query, max_results=max(1, min(int(max_results), 10))) or []
    except Exception as exc:  # noqa: BLE001 - said plainly, never replaced with made-up results
        raise JobError(f"The web search didn't work just now: {exc}") from exc
    if not found:
        raise JobError("The search found nothing. Try different words, or add a note by hand.")
    with SessionLocal() as db:
        row = _find(db, job)
        for f in found:
            db.add(JobResearchDB(job_id=row.id, title=str(f.get("title") or "")[:500], url=str(f.get("href") or "")[:1000] or None,
                                 note=str(f.get("body") or "")[:4000] or None, source="search", created_by=user.get("email", "system")))
        db.commit()
        jid = row.id
    return get(jid)


def po_for_vendor(sales_order_number: str, vendor_name: str) -> Optional[str]:
    """When the customer's order arrives, the vendor keeps the PO number it already has for this job."""
    with SessionLocal() as db:
        job = db.query(JobDB).filter(JobDB.sales_order_number == str(sales_order_number)).first()
        if job is None:
            return None
        want = (vendor_name or "").strip().casefold()
        for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job.id, PurchaseOrderDB.po_number.isnot(None), PurchaseOrderDB.status != "CANCELLED"):
            if _same_vendor(r.vendor, vendor_name):
                return str(r.po_number)
    return None


def _clean_line(value: Any, limit: int = 100) -> str:
    """One line of text: control and text-direction characters gone, spaces collapsed, cut at `limit`."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", str(value if value is not None else "")).split())[:limit]


def _plain_number(value: Any) -> Optional[Any]:
    """A plain finite decimal number written with ASCII digits (12, 12.5, 3772.91), or None: not '$1,000.00', 'ten', a list or 'NaN'."""
    from decimal import Decimal, InvalidOperation

    if isinstance(value, bool) or value is None or isinstance(value, (list, dict, tuple)):
        return None
    text = str(value).strip()
    if not text or not text.isascii() or not re.fullmatch(r"-?\d+(\.\d+)?", text):
        return None
    try:
        d = Decimal(text)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def sales_order_items(lines: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The checks on a sales order's lines (whole-number quantity, a plain price to the cent), shared by the preview and the confirm of Make the job."""
    items = []
    for n, ln in enumerate(lines, 1):
        qty, price = _plain_number(ln.get("quantity", 1)), _plain_number(ln.get("unit_price"))
        if qty is None or qty <= 0 or qty > 1_000_000 or qty != qty.to_integral_value():
            raise JobError(f"Line {n}: the quantity must be a whole number of pieces above zero, like 2.")
        if price is None:
            raise JobError(f"Line {n}: give the unit price as a plain number like 3772.91 (no $ or commas).")
        if price < 0 or price > 10_000_000:
            raise JobError(f"Line {n}: the unit price must be between 0 and 10,000,000.")
        if price != price.quantize(price.__class__("0.01")):
            raise JobError(f"Line {n}: the unit price must be to the cent (two decimals at most), like 3772.91.")
        text = _clean_line(ln.get("raw_item_text") or ln.get("description"), 300)
        if not text:
            raise JobError(f"Line {n}: give a description of what the customer ordered.")
        one = {"raw_item_text": text, "quantity": str(qty), "unit_price": str(price)}
        raw_part = ln.get("part")
        if raw_part not in (None, "") and not isinstance(raw_part, str):
            raise JobError(f"Line {n}: the part must be text, one of the offered part names.")
        part = _clean_line(raw_part, 100) if raw_part else ""
        if part:
            one["item_id"] = part                                   # the catalog part a person picked for this line
        items.append(one)
    return items


def sales_order_checks(customer: Any, lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    """EVERYTHING the sales order checks before it is made, run without making anything: the lines (sales_order_items), the customer being on the customer list, and every line matching a catalog part
    (the part a person picked, else the typed words). Raises JobError in the confirm's own words for a line or customer problem; a line that matches no part is not an error here but is returned with
    `needs_part` and `part_candidates` [{name, description, why}] so a person can pick; `ok` is true only when nothing is left to fix. The preview and the confirm both use this."""
    from app.core.container import get_entity_matcher
    from app.core.exceptions import EntityNotFoundError

    items = sales_order_items(lines)
    matcher = get_entity_matcher()
    try:
        matcher.match_customer(str(customer or ""))
    except EntityNotFoundError as exc:
        raise JobError(f"{str(customer or '').strip()[:120]} isn't on the customer list; add them first.") from exc
    out, ok = [], True
    cache = matcher.items_cache
    for n, it in enumerate(items, 1):
        picked = it.get("item_id")
        text = it["raw_item_text"]
        cands = [{"name": c["item_id"], "description": c["description"], "why": "closest catalog part to what was typed"} for c in catalog_search(text, 3)]
        if picked:                                                             # a pick is EXACTLY a catalog part id (an offered one or any other real one): never matched loosely, never "the closest to what was typed"
            rec = cache.get(picked) or cache.get(str(picked).upper())
            if rec is not None:
                out.append({"line": n, "matched": {"item_id": rec.get("item_id") or picked, "description": rec.get("description")}, "needs_part": False, "part_candidates": []})
                continue
            ok = False
            out.append({"line": n, "matched": None, "needs_part": True, "part_candidates": cands, "pick_refused": True,
                        "ask": "That is not one of the offered parts. Pick one of the parts listed for this line."})
            continue
        try:
            rec, _conf = matcher.match_item(text)
            out.append({"line": n, "matched": {"item_id": rec.get("item_id"), "description": rec.get("description")}, "needs_part": False, "part_candidates": []})
        except EntityNotFoundError:
            ok = False
            out.append({"line": n, "matched": None, "needs_part": True, "part_candidates": cands,
                        "ask": "Pick one of these parts, or ask for the part to be added (nothing is added to the catalog from here)."})
    bad = [(o["line"], items[o["line"] - 1]["raw_item_text"]) for o in out if o["needs_part"]]
    unresolved = "Some lines do not match a catalog part yet: " + "; ".join(f"line {n} (\"{t[:80]}\")" for n, t in bad) + ". Pick the part for each line and preview again. Nothing was made." if bad else ""
    return {"ok": ok, "lines": out, "unresolved": unresolved, "unresolved_lines": [n for n, _ in bad]}


def create_sales_order(job: Any, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """Allied's internal sales order for this job, from the customer's own reference and lines. Vendors that already have a PO on
    this job keep that PO number on the order (no second PO). One at a time, so two clicks make one order."""
    from app.core.exceptions import EntityNotFoundError
    from app.models.orders import InboundOrderRequest
    from app.services.order_orchestrator import OrderOrchestrator

    with _so_lock:
        j = get(job)
        if j["sales_order"]:
            raise JobError("This job already has a sales order.")
        ref = _clean_line(data.get("customer_reference"))
        address = "\n".join(_clean_line(p, 200) for p in str(data.get("shipping_address") or "").splitlines() if p.strip())
        lines = [ln for ln in (data.get("lines") or []) if isinstance(ln, dict) and (ln.get("description") or ln.get("raw_item_text"))]
        if not ref or not lines:
            raise JobError("Give the customer's own reference and at least one line (description, quantity, unit price).")
        if len(str(data.get("customer_reference") or "").strip()) > 100:
            raise JobError("The customer's reference is too long (at most 100 characters).")
        if len(address) > 500 or len(lines) > 100:
            raise JobError("The ship-to address is too long (at most 500 characters) or there are more than 100 lines.")
        items = sales_order_items(lines)
        try:
            req = InboundOrderRequest(customer_name=j["customer"] or "", customer_po_number=ref, shipping_address=address, line_items=items, job=j["ref"])
        except ValueError as exc:                 # a pydantic complaint is told in plain words, never as "ValidationError"
            raise JobError("The sales order could not be read: check the customer's reference, the address and every line's quantity and price.") from exc
        try:
            result = OrderOrchestrator().process_inbound_order(req, actor_email=user.get("email", "system"))
        except EntityNotFoundError as exc:
            q = (getattr(exc, "details", None) or {}).get("query") or ""
            close = catalog_search(q, 3)
            hint = ("; closest part names: " + ", ".join(f"{c['item_id']} ({c['description']})" for c in close)) if close else ""
            raise JobError(f"'{q}' isn't a part in our catalog yet{hint}. Pick one of those names, or ask for the part to be added.") from exc
        except JobError:
            raise
        except Exception as exc:  # noqa: BLE001 - the details go to the log, never to the screen
            logger.exception(f"Sales order for {j['ref']} failed: {exc}")
            raise JobError("The sales order could not be created. Check the customer's reference and the lines, then try again. If it keeps failing, the details are in the server log.") from exc
        so = str(result.sales_order_number)
        link_order(j["id"], so)
        _keep_job_pos(j["id"], so)
        return get(j["id"])


def _keep_job_pos(job_id: int, so: str) -> None:
    from app.core.container import get_entity_matcher

    vendors = get_entity_matcher().vendors_cache
    with SessionLocal() as db:
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == so).first()
        if order is None:
            return
        pos = dict(order.purchase_orders or {})
        for code, po in list(pos.items()):
            name = (vendors.get(code) or {}).get("vendor_name", code)
            keep = po_for_vendor(so, name)
            if keep:
                pos[code] = keep
        order.purchase_orders = pos
        db.commit()


def sales_order_sheet(job: Any) -> bytes:
    """Allied's Sales Order Information sheet. Filled from what the app already knows (dates, totals, vendors); anything it does not know
    stays blank, exactly as on the paper form, and nobody is asked to fill it in."""
    from app.models.db_models import ShipmentDB
    from app.services import order_documents

    j = get(job)
    if not j["sales_order"]:
        raise JobError("This job has no sales order yet.")
    with SessionLocal() as db:
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == j["sales_order"]["number"]).first()
        if order is None:
            raise LookupError("The sales order is missing.")
        lines = [ln for ln in (order.line_items or []) if isinstance(ln, dict)]
        vendors = []
        for p in j["purchase_orders"]:
            rec = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == j["id"], PurchaseOrderDB.po_number == p["po_number"]).first()
            line = db.query(VendorJobDB).filter(VendorJobDB.po_number == p["po_number"]).first()
            ship = db.query(ShipmentDB).filter(ShipmentDB.reference == f"PO {p['po_number']}").first()
            total = 0.0
            for ln in (rec.lines if rec else []) or []:
                try:
                    total += float(ln.get("amount") or 0)
                except (TypeError, ValueError):
                    pass
            vendors.append({"po_number": p["po_number"], "vendor": p["vendor"],
                            "po_date": rec.approved_at.strftime("%m/%d/%y") if rec and rec.approved_at else (line.ordered_on if line else None),
                            "drawing_approval_date": j["design"]["approved_at"][:10] if j["design"]["approved_at"] else None,
                            "po_total": total or None, "ship_date": line.promised_on if line else None,
                            "arrival_date": (ship.eta_current or ship.eta_original) if ship else None})
        one = len(lines) == 1
        info = {"customer_name": order.customer_name, "customer_reference": order.customer_po_number, "date": order.po_date, "ship_to": order.shipping_address,
                "quantity": str(lines[0].get("quantity", "")) if one else "",
                "description": ("; ".join(f"{ln.get('quantity', '')} x {ln.get('raw_item_text') or ln.get('description') or ''}" for ln in lines) if not one
                                else str(lines[0].get("raw_item_text") or lines[0].get("description") or "")),
                "sales_order_number": order.sales_order_number, "so_total": order.total_revenue, "vendors": vendors}
    return order_documents.sales_order_sheet_pdf(info)


def catalog_search(q: str, limit: int = 8) -> List[Dict[str, Any]]:
    """Catalog parts whose id or description looks like the text (for a pick-list). The exact part comes FIRST (its id or its description is exactly the text), then ids that start with it, then ids or
    descriptions that contain it, then the closest spelling."""
    import difflib

    from app.core.container import get_entity_matcher

    t = (q or "").strip().casefold()
    flat = lambda x: re.sub(r"\s+", "", str(x or "")).casefold()  # noqa: E731 - case and spaces never matter
    tf = flat(t)
    rows = []
    for item_id, rec in get_entity_matcher().items_cache.items():
        desc = str(rec.get("description") or rec.get("item_description") or rec.get("name") or "")
        iid, d = str(item_id).casefold(), desc.casefold()
        is_exact = bool(tf) and (flat(item_id) == tf or flat(desc) == tf)                       # exact ONLY when the whole id or the whole description is what was typed: a prefix is a candidate, never a pick
        if t and (iid == t or flat(item_id) == tf):
            score = 4.0
        elif t and (d == t or flat(desc) == tf):
            score = 3.5
        elif t and iid.startswith(t):
            score = 3.0 + 0.49 * len(t) / (len(iid) + 1)
        elif t and t in iid:
            score = 2.5 + len(t) / (len(iid) + 1)
        elif t and t in d:
            score = 2.0 + len(t) / (len(d) + 1)
        else:
            score = difflib.SequenceMatcher(None, t, f"{iid} {d}").ratio()
        rows.append((score, {"item_id": item_id, "description": desc, "exact": is_exact}))
    rows.sort(key=lambda x: -x[0])
    return [r for _, r in rows[:max(1, min(int(limit), 25))]]


def sales_order_prefill(job: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """What the "Make the sales order" dialog starts with, so nothing is retyped: the lines and prices from the job's approved quote sheet (else the customer's last order, line by line), the customer's own
    reference from the customer PO on the job, and the ship-to and terms from the customer record (else the last order's). Every line comes with its best catalog part, the exact one first. Nothing is saved."""
    from app.core.container import get_entity_matcher
    from app.models.db_models import JobDB, JobDocumentDB, OrderDB
    from app.services import make_the_job

    j = get(job)
    ref = None
    with SessionLocal() as db:
        doc = db.query(JobDocumentDB).filter(JobDocumentDB.job_id == j["id"], JobDocumentDB.kind == "customer_po").order_by(JobDocumentDB.id.desc()).first()
        if doc is not None:
            ref = str((doc.fields or {}).get("customer_reference") or "").strip() or None
        last = (db.query(OrderDB).filter(OrderDB.customer_name == (j["customer"] or ""), OrderDB.retired_at.is_(None)).order_by(OrderDB.id.desc()).first()) if j["customer"] else None
        last_lines = [dict(x) for x in (last.line_items or []) if isinstance(x, dict)] if last is not None else []
        last_ship, last_terms, last_so = (last.shipping_address, last.payment_terms, last.sales_order_number) if last is not None else (None, None, None)
    lines, source = [], None
    for ln in make_the_job._quote_lines(j, None):
        lines.append({**ln, "source": "quote_sheet"})
    if lines:
        source = "quote_sheet"
    for ln in lines:
        c = catalog_search(ln["description"], 3)
        ln["part"] = c[0]["item_id"] if c and c[0].get("exact") else None
        ln["part_candidates"] = c
    if not lines and last_lines:
        source = "last_order"
        for x in last_lines:
            desc = str(x.get("description") or x.get("raw_item_text") or "")
            c = catalog_search(str(x.get("item_id") or desc), 3)
            lines.append({"description": desc, "quantity": x.get("quantity"), "unit_price": x.get("unit_price"), "source": "last_order", "last_sales_order": last_so,
                          "part": str(x.get("item_id")) if x.get("item_id") else (c[0]["item_id"] if c and c[0].get("exact") else None), "part_candidates": c})
    cust = next((r for r in get_entity_matcher().customers_cache.values() if norm_name(str(r.get("customer_name") or "")) == norm_name(j["customer"] or "")), None) if j["customer"] else None
    ship = (str(cust.get("shipping_address") or "").strip() if cust else "") or (last_ship or "")
    return {"job": j["ref"], "customer": j["customer"], "customer_reference": ref, "lines": lines, "lines_source": source,
            "ship_to": {"address": ship or None, "source": "customer_record" if cust and str(cust.get("shipping_address") or "").strip() else ("last_order" if last_ship else None)},
            "payment_terms": (str(cust.get("payment_terms") or "").strip() if cust else "") or last_terms or None,
            "message": "Filled in from what Allied already knows. Check it, change anything, then create. Nothing was saved."}


_CORPORATE = {"ltd", "limited", "llc", "inc", "incorporated", "co", "corp", "corporation", "company", "gmbh", "sa", "lp", "llp", "pty", "plc",
              "有限公司", "公司", "有限责任公司"}


_LOOKALIKE = {c: l for c, l in zip("авеікмнорстухѕјԁһԛԝӏαεορικνυ",
                                   "abeikmhopctyxsjdhqwlaeopikvu")}      # Cyrillic and Greek letters that look like Latin ones: one name written either way
_GREEK_CAPITALS = str.maketrans("ΑΒΕΖΗΙΚΜΝΟΡΤΧΥ", "ABEZHIKMNOPTXY")     # read as capitals before case folding (capital Ν is an N, small ν is a v)


def norm_name(name: str) -> str:
    """A business name reduced for comparing: accents folded, case folded, punctuation gone, "Ltd/LLC/Inc/Co" dropped ("KWS LTD.", "kws ltd" and
    "KWS Ltd" are one name). Chinese and other letters are kept, so a name written only in Chinese is not reduced to nothing."""
    import unicodedata

    t = "".join(_LOOKALIKE.get(ch, ch) for ch in unicodedata.normalize("NFKD", (name or "").translate(_GREEK_CAPITALS).casefold()))
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = re.sub(r"\b([^\W\d_])\.", r"\1", t)            # "K.W.S." is "KWS" (a single letter followed by a dot; "4.5" is not an abbreviation)
    words = re.sub(r"[\W_]+", " ", t).split()
    if len(words) > 1 and words[0] == "the":
        words.pop(0)
    while len(words) > 1 and words[-1] in _CORPORATE:  # "Ltd", "LLC", "Co" only count at the end, and never empty a name
        words.pop()
    if words and words[-1] not in _CORPORATE:         # a Chinese ending written without a space ("淄博陶瓷有限公司", "股份有限公司", traditional 責) is the ending too, if a name is left
        tail = words[-1].replace("責", "责")
        for suffix in ("股份有限公司", "有限责任公司", "有限公司", "股份公司", "公司"):
            if tail.endswith(suffix) and len(tail) > len(suffix):
                words[-1] = tail[: -len(suffix)]
                break
    return " ".join(words)


_canon_cache: Dict[str, Any] = {"key": None, "map": {}}


def _canon_map() -> Dict[str, str]:
    """{cleaned name or id: the vendor list's full cleaned name}, built once per vendor list (it is rebuilt only when the list changes). Names win
    over ids, so a short id that equals another vendor's name can never take that vendor over."""
    try:
        from app.core.container import get_entity_matcher

        recs = get_entity_matcher().vendors_cache
    except Exception:  # noqa: BLE001 - no vendor list: no aliases
        return {}
    key = (id(recs), len(recs))
    if _canon_cache["key"] != key:
        out: Dict[str, str] = {}
        for rec in recs.values():
            full = norm_name(str(rec.get("vendor_name") or ""))
            if full:
                out[full] = full
        for rec in recs.values():
            full = norm_name(str(rec.get("vendor_name") or ""))
            vid = norm_name(str(rec.get("vendor_id") or ""))
            if full and vid and vid not in out:
                out[vid] = full
        _canon_cache.update(key=key, map=out)
    return _canon_cache["map"]


def canon_vendor(name: str) -> str:
    """A vendor's one name: the cleaned name, and when the vendor list knows the vendor by its short id or full name, the list's full name (so
    "ZIBO" and "Zibo Supereal Industrial Ceramic Co. Ltd" are one vendor, while "Shanghai Steel" and "Shanghai Metal" never are)."""
    n = norm_name(name)
    return _canon_map().get(n, n) if n else ""


def _same_vendor(a: str, b: str) -> bool:
    ca, cb = canon_vendor(a), canon_vendor(b)
    return bool(ca) and ca == cb


def same_customer(a: str, b: str) -> bool:
    """The same customer: equal names, or one is whole words of the other and at least six letters ("Owens Corning" matches "Owens Corning
    Insulating Systems"; "ACME" does not match "ACME Industrial")."""
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    return len(short.replace(" ", "")) >= 6 and set(short.split()) <= set(long.split())


def _open_job_pos(db, customer_name: str, vendor_names: List[str]) -> List[Dict[str, Any]]:
    """Numbered POs on jobs that have no sales order yet, for these vendors; with the job's customer and RFQ number."""
    out = []
    cust = (customer_name or "").strip().casefold()
    for job in db.query(JobDB).filter(JobDB.sales_order_number.is_(None), JobDB.closed_at.is_(None)).all():
        rfq = db.get(RfqDB, job.rfq_id) if job.rfq_id else None
        for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job.id, PurchaseOrderDB.po_number.isnot(None), PurchaseOrderDB.status != "CANCELLED"):
            if any(_same_vendor(r.vendor, v) for v in vendor_names):
                out.append({"job_id": job.id, "job": job.ref, "vendor": r.vendor, "po_number": str(r.po_number), "rfq": rfq.number if rfq else None,
                            "customer_ok": same_customer(customer_name, job.customer or "")})
    return out


def existing_pos(customer_name: str, vendor_names: List[str]) -> List[Dict[str, Any]]:
    """For the New-order check: vendors that already have a PO on an open job of this customer."""
    with SessionLocal() as db:
        return [{"vendor": c["vendor"], "po_number": c["po_number"], "job": c["job"]} for c in _open_job_pos(db, customer_name, vendor_names) if c["customer_ok"]]


def match_for_order(customer_name: str, vendor_names: List[str], texts: List[str], job_ref: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The job an arriving order belongs to: the one named, else the one whose RFQ number the order mentions, else the only open job of
    this customer with a PO to these vendors. When it is not clear (none, or several), nothing is guessed; a person picks."""
    with SessionLocal() as db:
        if job_ref:
            row = _find(db, job_ref)
            if row.sales_order_number:
                raise JobError(f"{row.ref} already has a sales order.")
            return {"id": row.id, "ref": row.ref}
        cands = _open_job_pos(db, customer_name, vendor_names)
        blob = " ".join(t for t in texts if t).casefold()
        by_rfq = {c["job_id"] for c in cands if c["rfq"] and c["rfq"].casefold() in blob}
        ids = by_rfq or {c["job_id"] for c in cands if c["customer_ok"]}
        if len(ids) != 1:
            return None
        row = db.get(JobDB, next(iter(ids)))
        return {"id": row.id, "ref": row.ref}


def po_number_on_job(job_id: int, vendor_name: str) -> Optional[str]:
    with SessionLocal() as db:
        for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == job_id, PurchaseOrderDB.po_number.isnot(None), PurchaseOrderDB.status != "CANCELLED"):
            if _same_vendor(r.vendor, vendor_name):
                return str(r.po_number)
    return None


def link_existing_order(job: Any, sales_order_number: str, user: Dict[str, Any]) -> Dict[str, Any]:
    """Ties an order that is already made to the job. A vendor PO on the order that was not sent yet takes the job's number; one
    that was already sent is listed as a duplicate for a person to sort out with the vendor."""
    from app.services.outbound_email_service import outbound_email_service

    so = str(sales_order_number or "").strip()
    _so_lock.acquire()
    try:
        return _link_existing_order(job, so, outbound_email_service)
    finally:
        _so_lock.release()


def _link_existing_order(job: Any, so: str, outbound_email_service) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _find(db, job)
        if row.sales_order_number:
            raise JobError(f"{row.ref} already has a sales order.")
        other = db.query(JobDB).filter(JobDB.sales_order_number == so).first()
        if other is not None:
            raise JobError(f"That order already belongs to {other.ref}.")
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == so).first()
        if order is None:
            raise LookupError(f"No order {so}.")
        job_id = row.id
    sent = set(outbound_email_service.really_sent("PURCHASE_ORDER"))      # from the send ledger, not the in-memory outbox
    with SessionLocal() as db:       # the PO records know exactly which were sent, however long ago
        sent |= {str(r.po_number) for r in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status.in_(("SENT", "ACKNOWLEDGED")),
                                                                              PurchaseOrderDB.po_number.isnot(None)).all()}
    from app.core.container import get_entity_matcher

    vendors = get_entity_matcher().vendors_cache
    duplicates = []
    with SessionLocal() as db:
        order = db.query(OrderDB).filter(OrderDB.sales_order_number == so).first()
        pos = dict(order.purchase_orders or {})
        for code, po in list(pos.items()):
            keep = po_number_on_job(job_id, (vendors.get(code) or {}).get("vendor_name", code))
            if keep and keep != str(po):
                if str(po) in sent:
                    duplicates.append({"vendor": (vendors.get(code) or {}).get("vendor_name", code), "order_po": str(po), "job_po": keep})
                else:
                    pos[code] = keep
        order.purchase_orders = pos
        db.commit()
    link_order(job_id, so)
    out = get(job_id)
    out["duplicates"] = duplicates
    return out


def _clean_text(v: Any, n: int = 64) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()[:n]


def record_vendor_quote(job: Any, vendor: str, fields: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """The vendor's quotation is in. Recorded as ONE document per vendor on the job (a second entry updates it), with only the facts given and
    checked: a total must be a real, non-negative number; a date must be a date. It then makes the PO DRAFT for that vendor (no number, nothing
    sent) and tells the managers, so the next step is a person's agreement. A vendor the RFQ never asked is accepted, with a warning."""
    import uuid

    from app.services import order_documents
    from app.services.coordination import notify, packets, purchase_orders

    import unicodedata

    vendor = " ".join("".join(ch for ch in unicodedata.normalize("NFKC", _clean_text(vendor, 120)) if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") or ch == " ").split())
    if not vendor:
        raise JobError("Say which vendor the quotation is from.")
    keep: Dict[str, str] = {}
    for k in ("quote_order_number", "date", "total", "lead_time", "valid_until", "currency"):
        v = _clean_text((fields or {}).get(k))
        if not v:
            continue
        if k == "currency":
            if not re.fullmatch(r"[A-Za-z]{3}", v):
                raise JobError("The currency is a three-letter code like USD or CNY.")
            keep["currency"] = v.upper()
            continue
        if k == "total":
            n, cur = order_documents.money(v)
            if n is None or n < 0:
                raise JobError("The total must be a number that is not negative, written like 1200.00 or 1,200.00 (a total written 1.234,50 is ambiguous: write it 1234.50).")
            v = f"{n:,.2f}"
            if cur:
                keep["currency"] = cur
        elif k in ("date", "valid_until"):
            if not packets.iso_date(v):
                raise JobError("The date was not understood. Use a date like 2026-09-01 or 9/1/26.")
            v = packets.iso_date(v)
        keep[k] = v
    warnings: List[str] = []
    _quote_lock.acquire()
    try:
        return _record_quote(job, vendor, keep, warnings, user)
    finally:
        _quote_lock.release()


def _record_quote(job: Any, vendor: str, keep: Dict[str, str], warnings: List[str], user: Dict[str, Any]) -> Dict[str, Any]:
    import uuid

    from app.services.coordination import notify, purchase_orders

    with SessionLocal() as db:
        row = _find(db, job)
        jid, ref, title, rfq_id = row.id, row.ref, row.title, row.rfq_id
        rfq = db.get(RfqDB, rfq_id) if rfq_id else None
        asked = [n.strip() for n in ((rfq.vendor if rfq else "") or "").split(",") if n.strip()]
        if asked and not any(_same_vendor(vendor, a) for a in asked):
            warnings.append(f"{vendor} is not one of the vendors this RFQ was sent to ({', '.join(asked)}).")
        existing = next((d for d in db.query(JobDocumentDB).filter(JobDocumentDB.job_id == jid, JobDocumentDB.kind == "vendor_quote").all()
                         if same_vendor_name(dict(d.fields or {}).get("vendor", ""), vendor)), None)
        if existing is not None:
            existing.fields = {**dict(existing.fields or {}), **keep, "vendor": vendor}
            warnings.append("A quotation from this vendor was already recorded; it was updated, not added twice.")
        else:
            db.add(JobDocumentDB(job_id=jid, kind="vendor_quote", label=f"Vendor quotation: {vendor}", page_from=1, page_to=1, fields={"vendor": vendor, **keep},
                                 source_name="entered by hand", source_sha=f"manual-{uuid.uuid4().hex}", created_by=user.get("email", "system")))
        db.commit()
    po = purchase_orders.create(jid, vendor, user)
    notify.notify("vendor_quote_in", f"vendor-quote:{jid}:{canon_vendor(vendor)}:{keep.get('total', '')}:{keep.get('date', '')}", f"{vendor}'s price is in for {ref}",
                  f"{vendor} quoted on {title}. When you agree the price: approve the design, then approve the purchase order (a draft is ready on the job)."
                  + (f" Note: {warnings[0]}" if warnings else ""), include_leadership=True, link=f"/jobs/{ref}")
    out = get(jid)
    out["purchase_order_draft"] = po["id"]
    out["warnings"] = warnings
    return out


def same_vendor_name(a: str, b: str) -> bool:
    return _same_vendor(a, b)
