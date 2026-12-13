"""Buttons for a job's next steps: each `next_steps` entry gets an `action` ({label, method, path, body}) the person may press, or `action: null` with a `locked_reason` when their role cannot.
Every action's body carries the job's `version` (a short token of the job's state); the action routes accept it and refuse a stale one (409, a plain sentence), so nobody acts on a job that changed under them.
Actions only point at routes that make drafts, ask a manager's approval or record what a person did: nothing here sends mail or moves money."""
import hashlib
from typing import Any, Dict, Optional

STAFF = ("ADMIN", "MANAGER", "OPERATOR")
MANAGERS = ("ADMIN", "MANAGER")
STALE = "This job changed after you opened it. Refresh it and try again."


def job_version(j: Dict[str, Any]) -> str:
    """A token for the job's state: what is done, its purchase orders and their statuses, the sales order and the design sign-off. It moves whenever one of those does."""
    pos = [(p.get("id"), p.get("status"), p.get("po_number")) for p in (j.get("purchase_orders") or []) if isinstance(p, dict)]
    key = repr((j.get("id"), j.get("stage"), list(j.get("done") or []), sorted(pos, key=str), (j.get("sales_order") or {}).get("number"),
                (j.get("design") or {}).get("approved_at"), len(j.get("shipments") or [])))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def check(job: Any, version: Optional[str]) -> None:
    """Raises JobStale when a version was sent and it is no longer the job's. No version sent: nothing is checked (the routes still work as before)."""
    if version in (None, ""):
        return
    from app.services.coordination import jobs

    j = jobs.get(job, staff=True)
    if str(version) != job_version(j):
        raise JobStale(STALE)


class JobStale(Exception):
    pass


def decorate(j: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """Adds `version` and, on each next step, `action` / `locked_reason` for this person's role. Works on the full job view; a list row (no purchase orders) is left alone."""
    if "purchase_orders" not in j:
        return j
    role = str((user or {}).get("role") or "VIEWER").upper()
    ref, v = j.get("ref"), job_version(j)
    j["version"] = v
    draft_po = next((p for p in (j.get("purchase_orders") or []) if isinstance(p, dict) and p.get("status") == "DRAFT" and p.get("id")), None)
    approved_po = next((p for p in (j.get("purchase_orders") or []) if isinstance(p, dict) and p.get("status") == "APPROVED" and p.get("id")), None)
    if role not in ("MANAGER", "ADMIN"):                                           # the deposit amount is money: managers and administrators only
        for w in j.get("waiting") or []:
            if isinstance(w, dict):
                w.pop("amount_due", None)
                w.pop("currency", None)
    can_mark = role in ("MANAGER", "ADMIN")
    if approved_po and not can_mark and role == "OPERATOR":
        from app.core.database import SessionLocal
        from app.models.db_models import PurchaseOrderDB

        with SessionLocal() as db:
            made_by = (db.get(PurchaseOrderDB, approved_po["id"]).created_by or "").strip().lower()
        can_mark = made_by == str((user or {}).get("email") or "").strip().lower()
    plan = {
        "send_po": ("Send the purchase order", "POST", f"/api/v1/purchase-orders/{(approved_po or {}).get('id')}/send", {"version": v}, STAFF, "Only staff can send a purchase order."),
        "mark_po_sent": ("I already sent this purchase order myself", "POST", f"/api/v1/purchase-orders/{(approved_po or {}).get('id')}/mark-sent", {"how": "email", "when": None, "note": "", "version": v}, STAFF,
                         "Only a manager, or the person who made this purchase order, can record that it was sent by hand."),
        "ask_vendor": ("Ask the vendor for a price", "POST", f"/api/v1/jobs/{ref}/purchase-orders", {"vendor": "", "version": v}, STAFF, "Only staff can start a purchase order."),
        "approve_design": ("Approve the design", "POST", f"/api/v1/jobs/{ref}/design/approve", {"version": v}, MANAGERS, "Only a manager can approve a design."),
        "approve_po": ("Approve the purchase order", "POST", f"/api/v1/purchase-orders/{(draft_po or {}).get('id')}/approve", {"version": v}, MANAGERS, "Only a manager can approve a purchase order."),
        "make_sales_order": ("Make the sales order", "POST", f"/api/v1/jobs/{ref}/sales-order", {"version": v}, MANAGERS, "Only a manager can make the sales order."),
        "ship": ("Record the shipment", "POST", "/api/v1/shipments", {"project_item_id": None}, STAFF, "Only staff can record a shipment."),
    }
    for step in j.get("next_steps") or []:
        label, method, path, body, roles, why = plan.get(step.get("key"), (None,) * 6)
        if label is None:
            step["action"], step["locked_reason"] = None, None
        elif step["key"] == "mark_po_sent" and not can_mark:
            step["action"], step["locked_reason"] = None, why
        elif step["key"] == "approve_po" and not draft_po:
            step["action"], step["locked_reason"] = None, "There is no draft purchase order to approve yet."
        elif role in roles:
            step["action"], step["locked_reason"] = {"label": label, "method": method, "path": path, "body": body}, None
        else:
            step["action"], step["locked_reason"] = None, why
    from app.services import row_rules

    j["next_action"] = row_rules.next_action("job", j, user)                      # the one best step, with its why: the first next step, as the versioned action
    return j
