"""Make the job: ONE action at the customer's PO (managers). It makes the job (if the quote has none yet) and the sales order record, and STAGES the monday row. It never
writes to monday: the row waits for a push. Preview first (nothing is made), then confirm with the preview's version; once only (a second confirm is refused and
points at what was made). The shipping wording is attached only if the owner's template file exists."""
import hashlib
import json
import threading
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.services.coordination import jobs

_lock = threading.RLock()


class MakeJobError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _clean(v: Any, n: int = 300) -> str:
    return " ".join(str(v or "").split())[:n]


def _target(job: Any, rfq: Any) -> Dict[str, Any]:
    """The existing job, or the RFQ the job will be made from. Returns {job: dict|None, rfq: dict|None}."""
    if job not in (None, ""):
        return {"job": jobs.get(job, staff=True), "rfq": None}
    if rfq in (None, ""):
        raise MakeJobError("Say which job, or which quote request the job is made from.")
    from app.services.coordination import rfqs

    r = rfqs.get(rfq)
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        row = db.query(JobDB).filter(JobDB.rfq_id == r["id"]).first()
    return {"job": jobs.get(row.id, staff=True) if row is not None else None, "rfq": r}


def _cents(v: Any) -> Any:
    """A price built from a sheet (markup, tax and tariff products) is rounded to the cent, half up, never rejected. Anything that is not a plain number is left as it is for the line check to explain."""
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

    try:
        d = Decimal(str(v).strip().replace(",", "").lstrip("$"))
    except (InvalidOperation, ValueError):
        return v
    return f"{d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}"


def _quote_lines(job: Optional[Dict[str, Any]], rfq: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The customer quote's lines (description, quantity, unit price) from the job's or request's approved quote sheet; empty when there is none."""
    from app.models.db_models import JobDB
    from app.services import customer_quote, job_checklist

    row = None
    if job is not None:
        with SessionLocal() as db:
            row = db.get(JobDB, job["id"])
    elif rfq is not None:
        row = type("R", (), {"id": -1, "rfq_id": rfq["id"]})()
    if row is None:
        return []
    for sid, ok in job_checklist._sheets(row):
        if ok:
            q = customer_quote.build(sid)
            return [{"description": i["description"], "quantity": i["quantity"], "unit_price": _cents(i["unit_price"])} for i in q["items"]]
    return []


def _shipping_wording() -> Dict[str, Any]:
    from app.services import vendor_price_request

    tpl = vendor_price_request.shipping_template()
    return {"present": bool(tpl.get("present")), "text": tpl.get("text") if tpl.get("present") else None, "note": tpl.get("note") or None, "source": tpl.get("source"), "is_default": bool(tpl.get("is_default"))}


def _vendor_quotes(job: Optional[Dict[str, Any]]) -> List[str]:
    """The vendors whose price is recorded on this job (a vendor PO draft is made only for these)."""
    if job is None:
        return []
    from app.models.db_models import JobDocumentDB

    with SessionLocal() as db:
        names = [str(dict(d.fields or {}).get("vendor") or "").strip() for d in db.query(JobDocumentDB).filter(JobDocumentDB.job_id == job["id"], JobDocumentDB.kind == "vendor_quote")]
    out: List[str] = []
    for n in names:
        if n and n.casefold() not in {x.casefold() for x in out}:
            out.append(n)
    return out


def _po_drafts(job: Optional[Dict[str, Any]], wording: Dict[str, Any], user: Dict[str, Any], make: bool) -> Dict[str, Any]:
    """Vendor PO drafts from the recorded vendor quotes: DRAFT only (no number, nothing approved or sent). The Allied drawings go with them when they are sent; the shipping wording is on the PO only when the template file exists."""
    quotes = _vendor_quotes(job)
    drawings = [f["name"] for f in ((job or {}).get("design") or {}).get("files", []) if f.get("design")]
    if not quotes:
        return {"drafted": [], "skipped": [{"vendor": None, "reason": "No vendor quote is recorded on this job yet, so no purchase order draft was made. Record the vendor's price first."}],
                "drawings": drawings, "shipping_wording": wording["present"]}
    from app.services.coordination import purchase_orders

    drafted, skipped = [], []
    for v in quotes:
        try:
            have = purchase_orders.find_for_vendor(job["id"], v)
            if make and not have:
                have = purchase_orders.create(job["ref"], v, user)
            drafted.append({"vendor": v, "po_id": (have or {}).get("id"), "status": (have or {}).get("status") or "DRAFT", "already_there": bool(have), "would_make": not have})
        except Exception as exc:  # noqa: BLE001 - one vendor's trouble is listed, the rest go on
            skipped.append({"vendor": v, "reason": str(exc)[:200]})
    return {"drafted": drafted, "skipped": skipped, "drawings": drawings, "shipping_wording": wording["present"]}


def _skipped(monday: Dict[str, Any], pos: Dict[str, Any], wording: Dict[str, Any]) -> List[Dict[str, str]]:
    """Everything that will NOT be made, each with its reason, in one list for the screen."""
    out = [{"what": f"Purchase order draft ({x['vendor']})" if x.get("vendor") else "Purchase order drafts", "reason": x["reason"]} for x in pos.get("skipped", [])]
    if monday.get("skipped"):
        out.append({"what": "monday row", "reason": str(monday["skipped"])})
    return out


def _norm(data: Dict[str, Any]) -> Dict[str, Any]:
    if data.get("part_choices") is not None and not isinstance(data.get("part_choices"), dict):
        raise MakeJobError('part_choices must be a map of line number to part name, like {"1": "PLATE-300XL-12"}.')
    if data.get("lines") is not None and not isinstance(data.get("lines"), list):
        raise MakeJobError("lines must be a list.")
    ref = _clean(data.get("customer_reference"), 100)
    if not ref:
        raise MakeJobError("Give the customer's PO number: the job is made when their PO comes in.")
    lines = [{"description": _clean(ln.get("description") or ln.get("raw_item_text"), 300), "quantity": ln.get("quantity", 1), "unit_price": ln.get("unit_price"),
             "part": ln.get("part") if ln.get("part") not in (None, "") else (data.get("part_choices") or {}).get(str(i))}
             for i, ln in enumerate((data.get("lines") or []), 1) if isinstance(ln, dict)]
    return {"customer_reference": ref, "shipping_address": "\n".join(_clean(p, 200) for p in str(data.get("shipping_address") or "").splitlines() if p.strip())[:500],
            "lines": lines, "board_id": _clean(data.get("board_id") or settings.MONDAY_PROJECTS_BOARD_ID, 40), "group": _clean(data.get("group"), 80) or None}


def _version(ref_key: str, n: Dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps([ref_key, n], sort_keys=True, default=str).encode()).hexdigest()[:16]


def _monday_plan(job_ref: Optional[str], name: str, board_id: str, group: Optional[str], user: Dict[str, Any], dry_run: bool) -> Dict[str, Any]:
    if not board_id:
        return {"staged": False, "skipped": "No projects board is set up (MONDAY_PROJECTS_BOARD_ID), so no monday row is staged."}
    if job_ref is None:
        return {"staged": False, "would_stage": True, "board_id": board_id, "name": name, "note": "The row is staged once the job exists."}
    from app.services import create_anything

    try:
        return create_anything.to_monday_stage("job", job_ref, board_id, group, user, dry_run=dry_run)
    except (ValueError, LookupError, KeyError) as exc:
        return {"staged": False, "skipped": str(exc)[:300]}


def run(job: Any, rfq: Any, data: Dict[str, Any], user: Dict[str, Any], confirm: Any = False, version: Optional[str] = None) -> Dict[str, Any]:
    """Preview (confirm not True) or make. See the module docstring."""
    if str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN"):
        raise MakeJobError("Only a manager makes the job. Ask a manager.", 403)
    t = _target(job, rfq)
    j, r = t["job"], t["rfq"]
    if j is not None and j.get("sales_order"):
        raise MakeJobError(f"{j['ref']} already has its sales order ({(j['sales_order'] or {}).get('number') or 'made'}). The job is made once; nothing was changed.", 409)
    n = _norm(data or {})
    if not n["lines"]:
        n["lines"] = _quote_lines(j, r)
        for i, ln in enumerate(n["lines"], 1):                                                   # a part picked for a sheet line (part_choices: {"1": "PLATE-300XL-12"})
            ln["part"] = (data.get("part_choices") or {}).get(str(i))
    if not n["lines"]:
        raise MakeJobError("There are no lines yet: approve the quote sheet first, or give the lines (description, quantity, unit price).")
    try:
        checks = jobs.sales_order_checks((j or {}).get("customer") or (r or {}).get("customer"), n["lines"])     # the SAME checks the confirm runs (lines, customer, catalog part)
    except jobs.JobError as exc:
        raise MakeJobError(str(exc), 422)
    key = j["ref"] if j else f"rfq:{r['id']}"
    ver = _version(key, n)
    customer = (j or {}).get("customer") or (r or {}).get("customer")
    title = (j or {}).get("title") or (r or {}).get("subject") or key
    wording = _shipping_wording()
    steps = [
        {"key": "job", "label": "The job", "will": ("Use " + j["ref"]) if j else f"Make the job from {r['number']}"},
        {"key": "sales_order", "label": "The sales order record", "will": f"For customer PO {n['customer_reference']}, {len(n['lines'])} line(s); no prices go to any vendor"},
        {"key": "packing_list", "label": "The packing list (no prices)", "will": "Made with the sales order; it has no prices, no vendor and no cost"},
        {"key": "order_info_sheet", "label": "The Sales Order Info Sheet", "will": "Ready to open as a PDF once the sales order exists (internal; never sent)"},
        {"key": "vendor_pos", "label": "Vendor purchase order drafts", "will": "A draft for each vendor whose price is recorded; not approved, not sent"},
        {"key": "monday_row", "label": "The monday row", "will": "Staged only: nothing is written to monday until a manager pushes"},
    ]
    monday = _monday_plan(j["ref"] if j else None, f"{title} ({customer})" if customer else title, n["board_id"], n["group"], user, dry_run=True)
    shipping = {"present": wording["present"], "attached": wording["present"], "source": wording.get("source"), "is_default": wording.get("is_default"),
                "note": (wording["note"] or "Allied's own shipping wording is on the vendor documents.")}
    plan_pos = _po_drafts(j, wording, user, make=False)
    if confirm is not True:
        return {"preview": True, "version": ver, "job": key, "customer": customer, "customer_reference": n["customer_reference"], "lines": [{**ln, **{k: c[k] for k in ("matched", "needs_part", "part_candidates")}, "pick_refused": bool(c.get("pick_refused")), "message": c.get("ask") if c.get("needs_part") else None} for ln, c in zip(n["lines"], checks["lines"])], "steps": steps, "monday": monday, "vendor_pos": plan_pos, "skipped": _skipped(monday, plan_pos, wording),
                "would_make": [s_["label"] for s_ in steps if not (s_["key"] == "vendor_pos" and not plan_pos["drafted"]) and not (s_["key"] == "monday_row" and monday.get("skipped"))],
                "shipping_wording": shipping, "ready": checks["ok"], "needs_part": not checks["ok"], "part_checks": checks["lines"],
                "message": ("Nothing was made. Read this, then confirm with this version to make the job." if checks["ok"]
                            else checks["unresolved"]),
                "unresolved_lines": checks["unresolved_lines"],
                "confirm": ({"label": "Make the job", "method": "POST", "body": {"confirm": True, "version": ver}} if checks["ok"] else None)}
    if not checks["ok"]:
        raise MakeJobError(checks["unresolved"], 422)
    if version != ver:
        raise MakeJobError("What this will make has changed since you read it (or no version was sent). Run the preview again, read it, then confirm.", 409)
    with _lock:
        if j is None:
            j = jobs.from_rfq(r["id"], user)
        if j.get("sales_order"):
            raise MakeJobError(f"{j['ref']} already has its sales order. The job is made once; nothing was changed.", 409)
        made = jobs.create_sales_order(j["ref"], {"customer_reference": n["customer_reference"], "shipping_address": n["shipping_address"], "lines": n["lines"]}, user)
        so_no = str((made.get("sales_order") or {}).get("number") or "")
        j = jobs.get(j["id"], staff=True)
        pos = _po_drafts(j, wording, user, make=True)
        staged = _monday_plan(j["ref"], f"{j['title']} ({customer})" if customer else j["title"], n["board_id"], n["group"], user, dry_run=False)
    audit_log("JOB_MADE", "jobs", j["ref"], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"customer PO {n['customer_reference']}, {len(n['lines'])} line(s); monday staged: {bool(staged.get('staged'))}")
    return {"preview": False, "made": True, "job": j["ref"], "sales_order": (made.get("sales_order") or {}).get("number"), "steps": steps, "monday": staged, "shipping_wording": shipping, "vendor_pos": pos, "skipped": _skipped(staged, pos, wording),
            "documents": {"packing_list": {"label": "Packing list (no prices)", "path": f"/api/v1/orders/{so_no}/packing-slip"} if so_no else None,
                          "order_info_sheet": {"label": "Sales Order Info Sheet (PDF)", "path": f"/api/v1/jobs/{j['ref']}/sales-order/sheet.pdf"}},
            "message": f"{j['ref']} is made with its sales order. " + (f"{len([d for d in pos['drafted'] if not d['already_there']])} vendor purchase order draft(s) made. " if pos["drafted"] else "No vendor purchase order drafts: " + pos["skipped"][0]["reason"] + " ") + ("The monday row is staged; nothing was sent to monday." if staged.get("staged") else "No monday row was staged: " + str(staged.get("skipped") or "see monday") + ".")}
