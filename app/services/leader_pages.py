"""Wave 2: the numbers a leader reads in a minute, the trust page, what changed since a person last looked, a caller's order status, repeat orders and past prices, a data-quality sweep, and the secretary's day.
Every function composes what the app already knows; none writes anything, sends anything or calls an AI. Each part is guarded: one that cannot be read says so and the rest still answer."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal


def _safe(fn, default):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - a part that cannot be read is shown as not read, never an error
        return default


def _manager(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


def _aware(at: Any) -> Optional[datetime]:
    if at is None:
        return None
    if isinstance(at, str):
        try:
            at = datetime.fromisoformat(at)
        except ValueError:
            return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _minutes_since(at: Any) -> Optional[int]:
    a = _aware(at)
    return None if a is None else max(0, int((datetime.now(timezone.utc) - a).total_seconds() // 60))


def _tone_by_age(minutes: Optional[int], green: int, amber: int) -> str:
    return "grey" if minutes is None else "green" if minutes <= green else "amber" if minutes <= amber else "red"


# ------------------------------------------------------------------------------------------------------------------------------------ B2: six numbers and the trust page
def numbers(user: Dict[str, Any]) -> Dict[str, Any]:
    """Six plain numbers: quotes waiting for an answer, vendor orders late, quiet shipments, drafts waiting, payments due (managers), orders and requests this week. Each: {key, label, value, detail, link, tone}."""
    from app.models.db_models import AssistantActionDB, OrderDB, RfqDB
    from app.services import payments
    from app.services.coordination import shipments, vendors

    now = datetime.now(timezone.utc)

    def quotes():
        with SessionLocal() as db:
            rows = db.query(RfqDB).filter(RfqDB.status == "QUOTE_SENT", RfqDB.closed_at.is_(None)).all()
        oldest = max((((now - _aware(r.quoted_at)).days) for r in rows if r.quoted_at), default=0)
        return {"value": len(rows), "detail": f"oldest waiting {oldest} days" if rows else "none waiting", "tone": "green" if not rows else "amber" if oldest < 30 else "red"}

    def late():
        rows = [j for j in vendors.overview()["jobs"] if j.get("state") in ("late", "will_miss")]
        return {"value": len(rows), "detail": "vendor orders late or going to miss their date", "tone": "green" if not rows else "amber" if len(rows) < 5 else "red"}

    def quiet():
        rows = [s for s in shipments.list_shipments(include_finished=False) if s.get("quiet_flag")]
        return {"value": len(rows), "detail": "shipments with no update for a while", "tone": "green" if not rows else "amber"}

    def drafts():
        with SessionLocal() as db:
            n = db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING").count()
        return {"value": n, "detail": "drafts and proposals waiting for a person's OK", "tone": "green" if n < 5 else "amber" if n < 20 else "red"}

    def due():
        rows = payments.due_list()
        total = sum((Decimal(r["amount"]) for r in rows), Decimal(0))
        return {"value": len(rows), "detail": f"vendor payments due, ${total:,.2f} in all" if rows else "none due", "tone": "green" if not rows else "amber"}

    def week():
        since = now - timedelta(days=7)
        with SessionLocal() as db:
            o = db.query(OrderDB).filter(OrderDB.created_at >= since).count() if hasattr(OrderDB, "created_at") else 0
            r = db.query(RfqDB).filter(RfqDB.received_at >= since).count()
        return {"value": o, "detail": f"orders in the last 7 days; {r} new requests for a quote", "tone": "grey"}

    spec = [("quotes_waiting", "Quotes waiting for an answer", quotes, "/rfqs"), ("vendors_late", "Vendor orders late", late, "/vendors"), ("shipments_quiet", "Quiet shipments", quiet, "/logistics"),
            ("drafts_waiting", "Drafts waiting", drafts, "/inbox"), ("payments_due", "Vendor payments due", due, "/payments"), ("this_week", "Orders this week", week, "/orders")]
    out = []
    for key, label, fn, link in spec:
        if key == "payments_due" and not _manager(user):
            out.append({"key": key, "label": label, "value": None, "detail": "managers only", "link": link, "tone": "grey"})
            continue
        got = _safe(fn, {"value": None, "detail": "could not be read", "tone": "grey"})
        out.append({"key": key, "label": label, "link": link, **got})
    return {"numbers": out, "as_of": now.isoformat()}


def trust() -> Dict[str, Any]:
    """Green, amber or red for what the app depends on: the last backup, mail read, monday read, a Sage file brought in, and sign-in trouble. Each: {key, label, tone, text}. Grey means not set up."""
    from app.models.db_models import AuditLogDB, SageImportDB
    from app.services import backups
    from app.services.coordination import boards
    from app.services.mailbox_poller import mailbox_poller

    items = []

    def backup():
        b = backups.plain_text()
        return {"tone": {"ok": "green", "stale": "amber", "failed": "red", "none": "red"}.get(b.get("state"), "grey"), "text": b.get("text")}

    def mail():
        st = mailbox_poller.status()
        if not st.get("enabled"):
            return {"tone": "grey", "text": st.get("detail") or "The mailbox is not set up."}
        m = _minutes_since(st.get("last_ok_at"))
        return {"tone": "red" if m is None else _tone_by_age(m, 30, 360), "text": "Mail was never read." if m is None else f"Mail was last read {m} minutes ago."}

    def monday():
        reads = [boards.last_read(b["read_at"]) for b in boards.boards()]
        if not reads:
            return {"tone": "grey", "text": "No monday board has been read yet."}
        worst = max((r["minutes_ago"] for r in reads if r["minutes_ago"] is not None), default=None)
        return {"tone": "red" if worst is None else _tone_by_age(worst, 120, 1440), "text": "monday was never read." if worst is None else f"The oldest monday board was read {worst} minutes ago."}

    def sage():
        with SessionLocal() as db:
            r = db.query(SageImportDB).order_by(SageImportDB.id.desc()).first()
        m = _minutes_since(r.imported_at) if r is not None else None
        return {"tone": "grey" if m is None else _tone_by_age(m, 7 * 1440, 30 * 1440), "text": "No Sage file has been brought in yet." if m is None else f"A Sage file was last brought in {m // 1440} days ago."}

    def signin():
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        with SessionLocal() as db:
            n = db.query(AuditLogDB).filter(AuditLogDB.timestamp >= since, AuditLogDB.action.in_(("LOGIN_FAILED", "REFRESH_REFUSED", "REFRESH_REUSE_DETECTED"))).count()
        return {"tone": "green" if n == 0 else "amber" if n < 20 else "red", "text": "No sign-in trouble in the last day." if n == 0 else f"{n} failed or refused sign-ins in the last day."}

    for key, label, fn in (("backup", "Backups", backup), ("mail", "Mail", mail), ("monday", "monday", monday), ("sage", "Sage files", sage), ("signin", "Sign-ins", signin)):
        items.append({"key": key, "label": label, **_safe(fn, {"tone": "grey", "text": "Could not be read."})})
    order = {"red": 3, "amber": 2, "green": 1, "grey": 0}
    return {"items": items, "overall": max((i["tone"] for i in items), key=lambda t: order[t], default="grey")}


# ------------------------------------------------------------------------------------------------------------------------------------ B3: what changed since I last looked
_LABEL = {"CREATE": "made", "UPDATE": "changed", "APPROVE": "approved", "SENT": "sent", "DELETE": "removed"}
_WHAT = {"RFQ": "a request for a quote", "JOB": "a job", "PURCHASE_ORDER": "a purchase order", "SHIPMENT": "a shipment", "ORDER": "an order", "QUOTE_SHEET": "a quote sheet", "PAYMENT_TRANCHE": "a payment step",
         "ENGINEER_GATE": "an engineer sign-off", "REDACTION": "a drawing check"}
_LINK = {"RFQ": "/rfqs", "JOB": "/jobs", "PURCHASE_ORDER": "/purchase-orders", "SHIPMENT": "/shipments", "ORDER": "/orders"}


def changes(user: Dict[str, Any], since: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
    """The business events since a moment (default: the last 24 hours), newest first, in plain words and without amounts. {since, now, count, items: [{at, who, text, link}]}."""
    from app.models.db_models import AuditLogDB

    now = datetime.now(timezone.utc)
    start = _aware(since) or now - timedelta(hours=24)
    start = max(start, now - timedelta(days=60))
    with SessionLocal() as db:
        rows = db.query(AuditLogDB).filter(AuditLogDB.timestamp > start, AuditLogDB.resource_type.in_(tuple(_WHAT))).order_by(AuditLogDB.timestamp.desc()).limit(max(1, min(int(limit), 300))).all()
    items = []
    for r in rows:
        verb = _LABEL.get(str(r.action).split("_")[-1], None) or str(r.action).replace("_", " ").lower()
        who = str(r.actor_email or "system").split("@")[0].replace(".", " ").title()
        items.append({"at": _aware(r.timestamp).isoformat(), "who": who, "text": f"{who} {verb} {_WHAT[r.resource_type]}{(' ' + str(r.resource_id)) if r.resource_id else ''}", "link": _LINK.get(r.resource_type)})
    return {"since": start.isoformat(), "now": now.isoformat(), "count": len(items), "items": items}


# ------------------------------------------------------------------------------------------------------------------------------------ B5: a caller asks where their order is
def status_lookup(q: str, limit: int = 10) -> Dict[str, Any]:
    """Orders found by the customer's PO number, our sales order number or the customer's name, each with a plain sentence of where it stands (made, with the vendor, shipped, late). No prices."""
    from app.models.db_models import OrderDB, PurchaseOrderDB, ShipmentDB, VendorJobDB

    q = " ".join(str(q or "").split())[:80]
    if len(q) < 2:
        return {"query": q, "matches": [], "note": "Give at least two letters of the customer's PO number or name."}
    like = f"%{q}%"
    out = []
    with SessionLocal() as db:
        rows = db.query(OrderDB).filter((OrderDB.customer_po_number.ilike(like)) | (OrderDB.sales_order_number.ilike(like)) | (OrderDB.customer_name.ilike(like))).order_by(OrderDB.id.desc()).limit(max(1, min(int(limit), 25))).all()
        for o in rows:
            lines = [f"Order received for {o.customer_name}, customer PO {o.customer_po_number}."]
            for vendor, po_no in (o.purchase_orders or {}).items():
                po = db.query(PurchaseOrderDB).filter(PurchaseOrderDB.po_number == str(po_no)).first()
                vj = db.query(VendorJobDB).filter((VendorJobDB.po_number == str(po_no)) | (VendorJobDB.purchase_order_id == (po.id if po else -1))).first()
                sh = db.query(ShipmentDB).filter(ShipmentDB.reference.ilike(f"%{po_no}%")).first()
                bit = f"Our order {po_no} with the vendor"
                if vj is not None and vj.shipped_on:
                    bit += f" shipped on {vj.shipped_on}"
                elif vj is not None and vj.promised_on:
                    bit += f" is promised for {vj.promised_on}"
                elif po is not None:
                    bit += f" is {str(po.status).lower().replace('_', ' ')}"
                if sh is not None:
                    bit += f"; the shipment is {str(sh.status).lower().replace('_', ' ')}" + (f", expected {sh.eta_current}" if sh.eta_current else "")
                lines.append(bit + ".")
            out.append({"customer": o.customer_name, "customer_po_number": o.customer_po_number, "sales_order_number": o.sales_order_number, "status": str(o.status), "text": " ".join(lines)})
    return {"query": q, "matches": out, "note": "" if out else "Nothing was found for that. Check the PO number, or try part of the customer's name."}


# ------------------------------------------------------------------------------------------------------------------------------------ B6: repeat orders and past prices
def _has_price(value: Any) -> bool:
    """True for a real, positive unit price; blank, zero and unreadable values are not prices."""
    try:
        return value not in (None, "") and float(str(value).replace(",", "").replace("$", "")) > 0
    except ValueError:
        return False


def repeat_finder(user: Dict[str, Any], customer: str = "", item: str = "", limit: int = 15) -> Dict[str, Any]:
    """Earlier orders for a customer and/or an item, and (managers only) what vendors charged for it before. Prices are never shown to anyone else."""
    from app.models.db_models import OrderDB, PurchaseOrderDB

    customer, item = " ".join(str(customer or "").split())[:80], " ".join(str(item or "").split())[:80]
    if len(customer) < 2 and len(item) < 2:
        return {"orders": [], "past_vendor_prices": None, "note": "Give a customer, an item, or both."}
    orders = []
    with SessionLocal() as db:
        q = db.query(OrderDB).order_by(OrderDB.id.desc())
        if len(customer) >= 2:
            q = q.filter(OrderDB.customer_name.ilike(f"%{customer}%"))
        for o in q.limit(300).all():
            lines = [ln for ln in (o.line_items or []) if isinstance(ln, dict)]
            hit = [ln for ln in lines if item.casefold() in (str(ln.get("raw_item_text") or "") + " " + str(ln.get("description") or "") + " " + str(ln.get("item_id") or "")).casefold()] if len(item) >= 2 else lines
            if hit:
                orders.append({"sales_order_number": o.sales_order_number, "customer": o.customer_name, "customer_po_number": o.customer_po_number, "quantity": [str(ln.get("quantity")) for ln in hit][:5], "what": [str(ln.get("raw_item_text") or ln.get("description") or "")[:80] for ln in hit][:5]})
            if len(orders) >= limit:
                break
        prices = None
        if _manager(user) and len(item) >= 2:
            prices = []
            for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.status != "CANCELLED").order_by(PurchaseOrderDB.id.desc()).limit(400).all():
                for ln in po.lines or []:
                    if isinstance(ln, dict) and item.casefold() in (str(ln.get("description") or "") + " " + str(ln.get("item") or "")).casefold() and _has_price(ln.get("unit_cost")):   # a line with no price says nothing about what the vendor charged
                        prices.append({"vendor": po.vendor, "po_number": po.po_number, "unit_cost": ln.get("unit_cost"), "quantity": ln.get("qty") or ln.get("quantity")})
                if len(prices) >= limit:
                    break
    return {"orders": orders, "past_vendor_prices": prices, "note": "" if orders else "No earlier order matches."}


# ------------------------------------------------------------------------------------------------------------------------------------ B8: data quality and who is overloaded
def quality_sweep() -> Dict[str, Any]:
    """Rows that look duplicated or forgotten, and how many reviews each engineer is holding. Read only; a person decides what to do with each."""
    from app.models.db_models import MondayMilestoneDB, OrderDB, RfqDB, VendorJobDB

    def dup_orders():
        with SessionLocal() as db:
            seen: Dict[tuple, List[str]] = {}
            for o in db.query(OrderDB).all():
                seen.setdefault((str(o.customer_name).strip().casefold(), str(o.customer_po_number).strip().casefold()), []).append(str(o.sales_order_number))
        return [{"customer_po_number": k[1], "orders": v} for k, v in seen.items() if len(v) > 1 and k[1]]

    def dup_vendor_jobs():
        with SessionLocal() as db:
            seen: Dict[tuple, List[int]] = {}
            for v in db.query(VendorJobDB).all():
                if v.po_number:
                    seen.setdefault((str(v.vendor).strip().casefold(), str(v.po_number).strip().casefold()), []).append(v.id)
        return [{"vendor": k[0], "po_number": k[1], "vendor_job_ids": v} for k, v in seen.items() if len(v) > 1]

    def stale_requests():
        cut = datetime.now(timezone.utc) - timedelta(days=60)
        with SessionLocal() as db:
            rows = db.query(RfqDB).filter(RfqDB.closed_at.is_(None), RfqDB.received_at < cut).order_by(RfqDB.received_at).limit(50).all()
            return [{"number": r.number, "customer": r.customer, "status": r.status, "days_old": (datetime.now(timezone.utc) - _aware(r.received_at)).days} for r in rows]

    def workload():
        counts: Dict[str, int] = {}
        with SessionLocal() as db:
            for m in db.query(MondayMilestoneDB).filter(MondayMilestoneDB.done.is_(False)).all():
                for e in (m.reviewer_emails or []):
                    counts[str(e).strip().lower()] = counts.get(str(e).strip().lower(), 0) + 1
        return [{"person": k, "open_reviews": v, "heavy": v >= 5} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]

    return {"duplicate_orders": _safe(dup_orders, []), "duplicate_vendor_jobs": _safe(dup_vendor_jobs, []), "old_open_requests": _safe(stale_requests, []), "engineer_workload": _safe(workload, []),
            "note": "These are things to look at, not things to delete. Nothing was changed."}


# ------------------------------------------------------------------------------------------------------------------------------------ B9: the secretary's day on one page
def secretary_day(user: Dict[str, Any]) -> Dict[str, Any]:
    """One page from what exists: the summary, who owes us, what is waiting after a delivery, the quotes that went quiet and the drafts waiting (who, what, why). {sections: [{key, label, count, items[<=6], link}]}."""
    from app.services import follow_ups, guide, my_day
    from app.services.assistant import agent

    def mail():
        s = guide.secretary_summary(user)["mail_needing_reply"]
        return s["count"], s["items"]

    def owe():
        c = my_day.chase(user)
        return c["total"], [{"who": r["who"], "what": r["what"], "age": r.get("age"), "draft_id": r.get("draft_id")} for r in c["items"][:6]]

    def after():
        a = follow_ups.listing()
        return a["total"], [{"reference": r["reference"], "next": r["next_step_text"], "days": r["days_since_delivery"]} for r in a["items"][:6]]

    def quiet_quotes():
        from app.models.db_models import RfqDB

        cut = datetime.now(timezone.utc) - timedelta(days=14)
        with SessionLocal() as db:
            rows = db.query(RfqDB).filter(RfqDB.status == "QUOTE_SENT", RfqDB.closed_at.is_(None), RfqDB.quoted_at < cut).order_by(RfqDB.quoted_at).limit(200).all()
            return len(rows), [{"number": r.number, "customer": r.customer, "days_quiet": (datetime.now(timezone.utc) - _aware(r.quoted_at)).days} for r in rows[:6]]

    def drafts():
        rows = [d for d in agent.pending(user) if d.get("tool") == "send_email"]
        return len(rows), [{"id": d["id"], "to": (d.get("args") or {}).get("to"), "subject": (d.get("args") or {}).get("subject"), "why": (d.get("args") or {}).get("why")} for d in rows[:6]]

    sections = []
    for key, label, fn, link in (("mail", "Mail needing a reply", mail, "/inbox"), ("owe", "Who owes us", owe, "/my-day"), ("after", "After delivery", after, "/logistics"),
                                 ("quiet_quotes", "Quotes with no answer for 2 weeks", quiet_quotes, "/rfqs"), ("drafts", "Drafts waiting for your OK", drafts, "/inbox")):
        count, items = _safe(fn, (0, []))
        sections.append({"key": key, "label": label, "count": count, "items": items, "link": link})
    return {"sections": sections, "total": sum(s["count"] for s in sections)}
