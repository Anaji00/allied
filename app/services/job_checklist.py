"""The per-job checklist in the order Allied works: ask vendors for a price, vendor prices in, freight quote, quote sheet, customer quote, packing list, sales order, purchase order, order info sheet, track in monday.
Each step is {key, label, state: done|ready|locked, why, action, ask_a_manager?, override?}. A locked step says why in plain words. The customer's PO comes
before the vendor's PO: a manager may go ahead without it by giving a written reason (audited); anyone else sees the reason and who to ask. Reading only."""
from typing import Any, Dict, List

from app.config import settings
from app.core.database import SessionLocal

_SENT = ("SENT", "ACKNOWLEDGED")


def gate_on() -> bool:
    return bool(getattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", True))


def customer_po_in(done: Any) -> bool:
    return "CUSTOMER_ORDERED" in set(done or [])


def _ask() -> Dict[str, Any]:
    from app.services import staff_names

    who = staff_names.who_to_ask()
    return {"label": "Ask a manager", "who": who, "text": f"Only a manager can go ahead without the customer's PO, and only with a reason in writing. Ask {who}."}


def _sheets(row: Any) -> List[Any]:
    from app.models.db_models import LandedCostSheetDB
    from sqlalchemy import or_

    with SessionLocal() as db:
        conds = [LandedCostSheetDB.job_id == row.id]
        if row.rfq_id:
            conds.append(LandedCostSheetDB.rfq_id == row.rfq_id)
        return [(s.id, bool(isinstance(s.lines, dict) and s.lines.get("approved"))) for s in db.query(LandedCostSheetDB).filter(or_(*conds)).order_by(LandedCostSheetDB.id.desc())]


def _asks_by_job() -> Dict[Any, Any]:
    """job id -> (how many "Request for quote" drafts were made for it and not cancelled, how many of those went out)."""
    from app.models.db_models import AssistantActionDB

    out: Dict[Any, Any] = {}
    with SessionLocal() as db:
        for a in db.query(AssistantActionDB).filter(AssistantActionDB.tool == "send_email").order_by(AssistantActionDB.created_at.desc()).limit(3000):
            args = a.args if isinstance(a.args, dict) else {}
            if args.get("_job_id") is not None and str(args.get("subject") or "").startswith("Request for quote") and a.status not in ("CANCELLED", "EXPIRED", "FAILED"):
                n, sent = out.get(args["_job_id"], (0, 0))
                out[args["_job_id"]] = (n + 1, sent + int(a.status == "DONE"))
    return out


def _early(row: Any) -> Dict[str, Any]:
    """Facts for the steps before the quote sheet: the 'please quote' drafts made for this job (by vendor address), the vendor quotes recorded, whether the request is for Allied's own stock, and the
    sheets' freight and origins."""
    from app.models.db_models import AssistantActionDB, JobDocumentDB, LandedCostSheetDB
    from sqlalchemy import or_

    out: Dict[str, Any] = {"asked": 0, "sent": 0, "quotes": 0, "priced": False, "stock": False, "freight": None, "sheet_id": None, "all_us": False}
    with SessionLocal() as db:
        from app.core import memo

        asks = memo.kept("job_checklist.asks", _asks_by_job).get(row.id) or (0, 0)          # ONE scan of the drafts for every job in a build, not one scan per job
        out["asked"], out["sent"] = asks
        from app.services import order_documents

        qdocs = db.query(JobDocumentDB).filter(JobDocumentDB.job_id == row.id, JobDocumentDB.kind == "vendor_quote").all()
        out["quotes"] = len(qdocs)
        out["priced"] = any((order_documents.money((dict(q.fields or {})).get("total"))[0] or 0) > 0 for q in qdocs)           # a price of 0 (or none) is not a price to start the quote sheet from
        conds = [LandedCostSheetDB.job_id == row.id]
        if row.rfq_id:
            conds.append(LandedCostSheetDB.rfq_id == row.rfq_id)
        sheet = db.query(LandedCostSheetDB).filter(or_(*conds)).order_by(LandedCostSheetDB.id.desc()).first()
        if sheet is not None:
            out["sheet_id"] = sheet.id
            out["freight"] = None if sheet.freight is None else float(sheet.freight)
            items = [i for i in ((sheet.lines or {}).get("items") or []) if isinstance(i, dict)] if isinstance(sheet.lines, dict) else []
            out["all_us"] = bool(items) and all(str(i.get("origin") or "").strip().upper() in ("US", "USA") for i in items)
        if row.rfq_id:
            from app.models.db_models import RfqDB

            r = db.get(RfqDB, row.rfq_id)
            vend = str(getattr(r, "vendor", "") or "").strip()
            if vend:
                try:
                    from app.services import master_vendors

                    out["stock"] = bool(master_vendors.is_internal(vend))
                except Exception:  # noqa: BLE001
                    out["stock"] = False
    return out


def _pricing(ref: Any) -> str:
    """Where the pricing steps (quote sheet, freight, customer quote) live on the job page: the exact path and query the screen opens."""
    return f"/jobs/{ref}?tab=pricing"


def build(row: Any, p: Dict[str, Any], done: List[str]) -> List[Dict[str, Any]]:
    d = set(done)
    pos = [x for x in (p.get("purchase_orders") or []) if isinstance(x, dict) and x.get("status") != "CANCELLED"]
    sent = [x for x in pos if x.get("status") in _SENT]
    approved_design = "DESIGN_APPROVED" in d
    cust_po = customer_po_in(d)
    sheets = _sheets(row)
    sheet_ok = any(ok for _, ok in sheets)
    ref = row.ref

    def step(key: str, label: str, state: str, why: str = "", action: Any = None, **more: Any) -> Dict[str, Any]:
        return {"key": key, "label": label, "state": state, "why": why or None, "action": action, **more}

    from app.services.coordination import purchase_orders

    out: List[Dict[str, Any]] = []
    e = _early(row)
    ordered = cust_po or bool(sent) or "CUSTOMER_ORDERED" in d
    no_vendor = e["stock"]
    if e["quotes"] or "VENDOR_QUOTE" in d:
        out.append(step("ask_vendors", "Ask vendors for a price", "done", f"{e['asked']} request(s) made." if e["asked"] else "The vendor's price is in."))
    elif no_vendor:
        out.append(step("ask_vendors", "Ask vendors for a price", "skipped", "This is Allied's own stock or shop work: no vendor price is needed."))
    elif e["asked"]:
        out.append(step("ask_vendors", "Ask vendors for a price", "done", f"{e['asked']} request(s) made" + (f", {e['sent']} sent." if e["sent"] else ": they wait for a person to send them."), {"label": "Ask more vendors", "method": "POST", "path": "/api/v1/vendor-price-requests", "body": {"job": ref, "vendors": [], "note": ""}, "needs_input": ["vendors"]}))
    elif ordered:
        out.append(step("ask_vendors", "Ask vendors for a price", "skipped", "The customer's order is already in."))
    else:
        out.append(step("ask_vendors", "Ask vendors for a price", "ready", "Pick the vendors and draft a 'please quote' email for each. Nothing is sent until a person approves it.",
                        {"label": "Ask vendors for a price", "method": "POST", "path": "/api/v1/vendor-price-requests", "body": {"job": ref, "vendors": [], "note": ""}, "needs_input": ["vendors"]}))
    record = {"label": "I have the vendor's price", "method": "POST", "path": f"/api/v1/jobs/{ref}/vendor-quotes", "body": {"vendor": "", "total": "", "lead_time": "", "currency": ""}, "needs_input": ["vendor", "total"],
              "read_ai": {"label": "Read the vendor's quote with the AI", "method": "POST", "path": "/api/v1/quote-sheets/read-vendor-quote-ai", "body": {"text": ""}, "needs_input": ["text"], "note": "A proposal to check; nothing is saved."}}
    if e["quotes"] or "VENDOR_QUOTE" in d:
        asked = max(e["asked"], 1)
        out.append(step("vendor_prices", "Vendor prices in", "done" if e["quotes"] >= asked or not e["asked"] else "ready",
                        f"{e['quotes']} price(s) recorded." if e["quotes"] >= asked or not e["asked"] else f"{e['quotes']} of {e['asked']} vendor price(s) are in.", None if e["quotes"] >= asked or not e["asked"] else record))
    elif no_vendor:
        out.append(step("vendor_prices", "Vendor prices in", "skipped", "No vendor price is needed for stock or shop work."))
    elif ordered:
        out.append(step("vendor_prices", "Vendor prices in", "skipped", "The customer's order is already in."))
    elif e["asked"]:
        out.append(step("vendor_prices", "Vendor prices in", "ready", "Record each vendor's price when it arrives.", record))
    else:
        out.append(step("vendor_prices", "Vendor prices in", "locked", "Ask the vendors for a price first."))
    forwarder = ({"label": "Ask the forwarder for a freight quote", "method": "POST", "path": f"/api/v1/quote-sheets/{e['sheet_id']}/forwarder-request", "body": {"to": "", "note": ""}, "needs_input": ["to"],
                  "note": "A draft with weights only (no prices, no customer); nothing is sent."} if e["sheet_id"] else None)
    if e["freight"] is not None:
        out.append(step("freight_quote", "Freight quote", "done", "A freight price is on the quote sheet."))
    elif e["all_us"] or no_vendor:
        out.append(step("freight_quote", "Freight quote", "skipped", "Made in the US or from stock: no overseas freight to quote."))
    elif ordered:
        out.append(step("freight_quote", "Freight quote", "skipped", "The customer's order is already in."))
    elif not (e["quotes"] or "VENDOR_QUOTE" in d):
        out.append(step("freight_quote", "Freight quote", "locked", "Vendor prices first: the forwarder needs the weights."))
    elif forwarder is None:
        out.append(step("freight_quote", "Freight quote", "ready", "Start the quote sheet with the weights, then ask the forwarder.", {"label": "Start the quote sheet", "method": "LINK", "path": _pricing(ref)}))
    else:
        out.append(step("freight_quote", "Freight quote", "ready", "Ask the forwarder for a freight price, then type it on the quote sheet.", forwarder))
    if sheet_ok:
        out.append(step("quote_sheet", "Quote sheet", "done", "The per-item markup sheet is approved.", {"label": "Open the quote sheet", "method": "LINK", "path": _pricing(ref)}))
    elif not sheets and not (e["priced"] or no_vendor or ordered):
        out.append(step("quote_sheet", "Quote sheet", "locked", "No vendor price yet: record the vendor's price first, then start the quote sheet from it.", None))
    else:
        out.append(step("quote_sheet", "Quote sheet", "ready", "Work out the price of every item and approve the sheet." if sheets else "Start the quote sheet from the vendor's price.",
                        {"label": "Open the quote sheet" if sheets else "Start the quote sheet", "method": "LINK", "path": _pricing(ref)}))
    if "CUSTOMER_QUOTED" in d or cust_po:
        out.append(step("customer_quote", "Customer quote", "done", "The customer has the quote."))
    elif sheet_ok:
        out.append(step("customer_quote", "Customer quote", "ready", "Make the customer's quote from the approved sheet and send it for approval.", {"label": "Open the customer quote", "method": "LINK", "path": _pricing(ref)}))
    else:
        out.append(step("customer_quote", "Customer quote", "locked", "Approve the quote sheet first."))
    wait_cust = "Waiting for the customer's PO."
    out.append(step("packing_list", "Packing list", "done" if "SHIPPED" in d else ("ready" if cust_po else "locked"),
                    "" if cust_po else wait_cust, {"label": "Open the packing list", "method": "LINK", "path": f"/jobs/{ref}?tab=shipping"} if cust_po else None))
    so = bool(row.sales_order_number) or "SO_CREATED" in d
    can_make = cust_po or "CUSTOMER_QUOTED" in d                          # the customer's PO number is typed into "Make the job", so it is offered as soon as the customer has the quote
    make = {"label": "Make the job", "method": "POST", "path": "/api/v1/jobs/make", "body": {"job": ref, "customer_reference": "", "confirm": False}, "needs_input": ["customer_reference"], "role": "MANAGER",
            "note": "Shows what will be made first; nothing is made until you confirm."}
    out.append(step("sales_order", "Sales order", "done" if so else ("ready" if can_make else "locked"),
                    "" if so else ("Enter the customer's PO number to make the job and the sales order." if can_make else "Waiting for the customer's quote to go out, then their PO."), make if (can_make and not so) else None))
    if sent:
        out.append(step("purchase_order", "Purchase order", "done", "The purchase order has gone to the vendor.", {"label": "Open the purchase order", "method": "LINK", "path": purchase_orders.po_link(sent[0].get("id"), sent[0].get("po_number"), known=True)}))
    else:
        drafts = [x for x in pos if x.get("status") == "DRAFT"]
        approved_po = any(x.get("status") == "APPROVED" for x in pos)
        empty = [x for x in drafts if not x.get("line_count")]
        first = (drafts or pos or [None])[0]
        open_po = {"label": "Open the purchase order", "method": "LINK", "path": purchase_orders.po_link(first["id"], first.get("po_number"), known=True) if first else f"/jobs/{ref}"}
        # the FIRST real blocker, in the order the approval itself checks them: design -> lines -> the customer's PO -> the vendor's email
        if not approved_design and not approved_po:
            out.append(step("purchase_order", "Purchase order", "locked", "A manager approves the design first.", None, blocker="design"))
        elif empty and not approved_po:
            out.append(step("purchase_order", "Purchase order", "locked", "The purchase order has no lines yet: add the lines (the items and quantities), then approve it.",
                            {"label": "Add the lines", "method": "PATCH", "path": f"/api/v1/purchase-orders/{empty[0]['id']}", "body": {"lines": []}, "needs_input": ["lines"], "po_id": empty[0]["id"]}, blocker="lines"))
        elif gate_on() and not cust_po and not approved_po:
            overrides = [{"label": f"Go ahead without the customer's PO ({x.get('vendor')})", "method": "POST", "path": f"/api/v1/purchase-orders/{x['id']}/approve", "body": {"override_reason": ""},
                          "needs_reason": True, "needs_input": ["override_reason"], "role": "MANAGER", "po_id": x["id"], "vendor": x.get("vendor"), "note": "Approves this purchase order with the reason; it is written to the audit log."}
                         for x in drafts]                                       # offered ONLY here: design approved and lines present, the customer's PO is the one thing left
            out.append(step("purchase_order", "Purchase order", "locked", "The customer's PO has to come first. Ask the customer for it, or a manager goes ahead with a reason in writing.", None, ask_a_manager=_ask(),
                            override=overrides[0] if overrides else None, overrides=overrides, blocker="customer_po"))
        else:
            out.append(step("purchase_order", "Purchase order", "ready", "Make, approve and send the purchase order to the vendor.", open_po))
    since = min((str(x.get("sent_at")) for x in sent if x.get("sent_at")), default=None)
    out.append(step("order_info_sheet", "Order info sheet", "ready" if sent else "locked", "The purchase order is sent: make the Sales Order Information sheet." if sent else "Once the purchase order is sent.",
                    {"label": "Open the info sheet (PDF)", "method": "GET", "path": f"/api/v1/jobs/{ref}/sales-order/sheet.pdf"} if sent else None, ready_since=since))
    linked = bool(row.monday_item_id)
    monday_off = bool(settings.MONDAY_SIMULATION_MODE) or not bool(getattr(settings, "MONDAY_AUTO_SYNC_JOBS", True))
    if linked:
        out.append(step("track_in_monday", "Track in monday", "done", "This job is linked to its monday row.", None))
    elif monday_off:
        out.append(step("track_in_monday", "Track in monday", "skipped", "monday is off here, so nothing is tracked there.", None))
    else:
        out.append(step("track_in_monday", "Track in monday", "ready" if so else "locked",
                        "Add the job to the monday board (staged first; nothing is written until you push)." if so else "After the sales order.", None))
    return out


def for_role(checklist: Any, manager: bool) -> Any:
    """What a person may be handed. Manager-only actions (go ahead without the customer's PO, Make the job) are for managers and administrators; anyone else keeps the reason and `ask_a_manager`, with no
    action to call and no override. Returns a new list; the input is not changed."""
    if manager or not isinstance(checklist, list):
        return checklist
    out = []
    for st in checklist:
        if not isinstance(st, dict):
            out.append(st)
            continue
        st = dict(st)
        st.pop("override", None)
        st.pop("overrides", None)
        act = st.get("action")
        if isinstance(act, dict) and str(act.get("role") or "").upper() == "MANAGER":
            st["action"] = None
            st.setdefault("ask_a_manager", _ask_make())
        out.append(st)
    return out


def _ask_make() -> Dict[str, Any]:
    from app.services import staff_names

    who = staff_names.who_to_ask()
    return {"label": "Ask a manager", "who": who, "text": f"Only a manager can do this step. Ask {who}."}
