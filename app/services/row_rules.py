"""What one person may do with one row of a list: `editable` + `locked_reason` (why not, in a plain sentence) and `actions` ({label, method, path, body?}), worked out from the person's role and the row's own state.
The same rules the routes enforce, so a screen can grey a field or hide a button instead of trying and failing; the routes still check everything themselves. Reading only: nothing here changes a row.
Actions only ever point at routes that stage a change, make a draft or record something a person asked for: nothing sends mail or moves money by itself."""
from typing import Any, Dict, List, Optional, Tuple

STAFF = ("ADMIN", "MANAGER", "OPERATOR")
MANAGERS = ("ADMIN", "MANAGER")
_VIEWER_REASON = "You can look at this, but only staff can change it."


def _role(user: Dict[str, Any]) -> str:
    return str((user or {}).get("role") or "VIEWER").upper()


def _act(label: str, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"label": label, "method": method, "path": path}
    if body is not None:
        out["body"] = body
    return out


def _rfq(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    from app.services.coordination.rfqs import CLOSED

    acts: List[Dict[str, Any]] = []
    rid = row.get("id")
    if role in MANAGERS and rid is not None and row.get("status") not in CLOSED and not row.get("job_ref"):
        acts.append(_act("Make the job", "POST", f"/api/v1/jobs/from-rfq/{rid}", {"confirm": False}))
    if row.get("job_ref"):
        acts.append(_act("Open the job", "GET", f"/api/v1/jobs/{row['job_ref']}"))
    if role not in STAFF:
        return False, _VIEWER_REASON, acts
    if row.get("status") in CLOSED:
        return False, f"This request is closed ({str(row.get('status')).replace('_', ' ').lower()}), so what it asks for cannot change.", acts
    return True, None, acts                                  # moving it along or recording the quote needs typed input, so it is a panel (PATCH /rfqs/{id}), not a one-click action


def _vendor_job(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    acts: List[Dict[str, Any]] = []
    jid = row.get("id")
    if role in STAFF and jid is not None:
        acts.append(_act("Record a date or detail", "PATCH", f"/api/v1/vendors/{jid}"))
        acts.append(_act("Draft a note to the vendor", "POST", "/api/v1/ai/vendor-reply-draft", {"vendor_job_id": jid}))     # a draft only: nothing is sent until a person sends it
    return (True, None, acts) if role in STAFF else (False, _VIEWER_REASON, acts)


def _shipment(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    acts: List[Dict[str, Any]] = []
    sid = row.get("id")
    if role in STAFF and sid is not None:
        acts.append(_act("Record a status or date", "PATCH", f"/api/v1/shipments/{sid}"))
        if row.get("needs_pod") or row.get("needs_freight_invoice"):
            acts.append(_act("File a delivery paper", "POST", f"/api/v1/follow-ups/logistics/{sid}/file"))
    return (True, None, acts) if role in STAFF else (False, _VIEWER_REASON, acts)


def _order(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    acts: List[Dict[str, Any]] = []
    so = row.get("sales_order_number")
    if row.get("job_ref"):
        acts.append(_act("Open the job", "GET", f"/api/v1/jobs/{row['job_ref']}"))
    if so and row.get("has_packing_slip") and role in STAFF:
        acts.append(_act("Packing slip", "GET", f"/api/v1/orders/{so}/packing-slip"))
    if role not in STAFF:
        return False, _VIEWER_REASON, acts
    if so:
        acts.append(_act("Change a field", "PATCH", f"/api/v1/records/order/{so}", {"field": "", "text": ""}))      # only the internal notes of an order can be typed over; the fields call says which
    return True, None, acts


def _lead(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    acts: List[Dict[str, Any]] = []
    lid = row.get("id")
    if role in STAFF and lid is not None:
        acts.append(_act("Change the lead", "PATCH", f"/api/v1/leads/{lid}"))
        acts.append(_act("Draft outreach", "POST", f"/api/v1/leads/{lid}/outreach"))                  # a draft in the approval queue: never sent by this call
    return (True, None, acts) if role in STAFF else (False, _VIEWER_REASON, acts)


def _record(row: Dict[str, Any], role: str) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
    acts: List[Dict[str, Any]] = []
    if row.get("id") and role in STAFF:
        acts.append(_act("Open the company page", "GET", f"/api/v1/accounts/{row['id']}"))
    kind, ref = row.get("kind"), row.get("ref")
    if kind == "carrier":
        return False, "Carriers have no editable record here; their rates are changed under Carriers.", acts
    if role not in STAFF:
        return False, _VIEWER_REASON, acts
    if kind in ("customer", "vendor") and ref is not None:
        from urllib.parse import quote

        acts.append(_act("Change a detail", "PATCH", f"/api/v1/records/{kind}/{quote(str(ref), safe='')}", {"field": "", "text": ""}))
        return True, None, acts
    return False, "This kind of record is not edited here.", acts


_KINDS = {"rfq": _rfq, "vendor_job": _vendor_job, "shipment": _shipment, "order": _order, "lead": _lead, "record": _record}


def _na(label: str, method: Optional[str], path: Optional[str], why: str, body: Optional[Dict[str, Any]] = None, locked: Optional[str] = None) -> Dict[str, Any]:
    """The ONE best next step of a row: {label, method, path, body?, why, locked_reason}. method and path are null (with locked_reason) when this person may not do it. Anything that goes to a
    person outside Allied is a DRAFT that waits for approval; nothing here sends or moves money."""
    out: Dict[str, Any] = {"label": label, "method": None if locked else method, "path": None if locked else path, "why": why, "locked_reason": locked}
    if body is not None and not locked:
        out["body"] = body
    return out


def _lock(label: str, why: str, reason: str) -> Dict[str, Any]:
    return _na(label, None, None, why, locked=reason)


def next_action(kind: str, row: Dict[str, Any], user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The single best action for a row, with a plain "why this" sentence. None when there is nothing to do (finished, closed)."""
    role = _role(user)
    staff = role in STAFF
    mgr = role in MANAGERS
    me = str((user or {}).get("email") or "")
    rid = row.get("id")
    if kind == "rfq":
        from app.services.coordination.rfqs import CLOSED

        if row.get("status") in CLOSED:
            return None
        if str(row.get("status") or "").upper() == "NEW" and not row.get("owner_email") and rid is not None:
            why = "Nobody owns this new request yet."
            return _na("Take it", "PATCH", f"/api/v1/records/rfq/{rid}", why, {"field": "owner_email", "text": me}) if staff else _lock("Take it", why, _VIEWER_REASON)
        if row.get("job_ref"):
            return _na("Open the job", "GET", f"/api/v1/jobs/{row['job_ref']}", "The job holds the next steps for this request.")
        if rid is not None:
            why = "This request has no job yet; the job tracks design, vendors and the order."
            return (_na("Make the job", "POST", f"/api/v1/jobs/from-rfq/{rid}", why, {"confirm": False}) if role in MANAGERS
                    else _lock("Make the job", why, "A manager makes the job." if staff else _VIEWER_REASON))
        return None
    if kind == "job":
        steps = row.get("next_steps") or []
        ref = row.get("ref")
        if not ref:
            return None
        if not steps:
            return _na("Open the job", "GET", f"/api/v1/jobs/{ref}", "See where this job stands.")
        first = steps[0]
        act = first.get("action")
        text = first.get("text") or ""
        if isinstance(act, dict):
            return {**_na(act.get("label") or "Next step", act.get("method"), act.get("path"), text, act.get("body")), "key": first.get("key")}
        if first.get("locked_reason"):
            return {**_lock(str(text)[:60] or "Next step", text, first["locked_reason"]), "key": first.get("key")}
        return {**_na("Open the job", "GET", f"/api/v1/jobs/{ref}", text or "See the next step on the job page."), "key": first.get("key")}      # list rows: the job page holds the versioned action
    if kind == "vendor_job":
        if rid is None or row.get("shipped_on"):
            return None
        state = str(row.get("state") or "")
        why = row.get("next_step_suggested") or "Keep the vendor's dates up to date."
        if not staff:
            return _lock("Draft a note to the vendor", why, _VIEWER_REASON)
        if state in ("late", "will_miss", "at_risk", "no_ack", "checkin", "no_dates"):
            return _na("Draft a chase to the vendor", "POST", "/api/v1/ai/vendor-reply-draft", why, {"vendor_job_id": rid, "kind": "chase"})       # a draft: nothing is sent until a person sends it
        return _na("Record a date or detail", "PATCH", f"/api/v1/vendors/{rid}", why, {})
    if kind == "shipment":
        done = str(row.get("status") or "").upper() in ("DELIVERED", "CLOSED", "CANCELLED")
        papers = bool(row.get("needs_pod") or row.get("needs_freight_invoice"))
        if rid is None or (done and not papers):
            return None
        if not staff:
            return _lock("Record a status or date", "Someone must record where this shipment is.", _VIEWER_REASON)
        if papers:
            what = "the proof of delivery" if row.get("needs_pod") else "the freight invoice"
            return _na("File a delivery paper", "POST", f"/api/v1/follow-ups/logistics/{rid}/file", f"The shipment is delivered but {what} is not filed yet.")
        flags = row.get("flags") or []
        return _na("Record a status or date", "PATCH", f"/api/v1/shipments/{rid}", ("; ".join(str(f) for f in flags)[:160] if flags else "Keep the status and dates current."), {})
    if kind == "lead":
        status = str(row.get("status") or "")
        if rid is None or status in ("Won", "Lost", "Do not contact"):
            return None
        if not staff:
            return _lock("Draft outreach", "A lead waits for a first message.", _VIEWER_REASON)
        if status in ("Found", "Qualified"):
            return _na("Draft outreach", "POST", f"/api/v1/leads/{rid}/outreach", "No message has gone to this lead yet; the draft waits in the approval queue.")
        return _na("Change the lead", "PATCH", f"/api/v1/leads/{rid}", "Record what happened with this lead.", {})
    if kind == "record":
        if row.get("kind") in ("customer", "vendor") and row.get("id") and staff:
            return _na("Open the company page", "GET", f"/api/v1/accounts/{row['id']}", "The company page shows its people, orders and notes, and how it wants to be invoiced.")
        return None
    if kind == "po":
        rid = row.get("id") or row.get("purchase_order_id")                          # the PO table's rows name it purchase_order_id
        st = str(row.get("status") or "").upper()
        if rid is None:
            return None                                                             # a vendor line with no purchase order record of its own
        if st == "DRAFT":
            why = "The draft is ready for a manager to approve."
            return _na("Approve the purchase order", "POST", f"/api/v1/purchase-orders/{rid}/approve", why, {}) if mgr else _lock("Approve the purchase order", why, "Only a manager can approve a purchase order.")
        if st == "APPROVED" and row.get("send_queued"):
            return _na("Waiting to send", "GET", f"/api/v1/purchase-orders/{rid}", "Queued: you confirmed, but email is off here, so nothing has gone to the vendor yet.")
        if st == "APPROVED":
            why = "Approved, not sent: one step shows the vendor email, and your OK sends it (nothing goes out before you confirm)."
            return _na("Send the purchase order", "POST", f"/api/v1/purchase-orders/{rid}/send", why, {}) if staff else _lock("Send the purchase order", why, _VIEWER_REASON)
        if st == "SENT":
            why = "Sent: record when the vendor confirms it."
            return _na("Mark as acknowledged", "POST", f"/api/v1/purchase-orders/{rid}/acknowledge", why, {}) if staff else _lock("Mark as acknowledged", why, _VIEWER_REASON)
        return None
    if kind == "order":
        if row.get("job_ref"):
            return _na("Open the job", "GET", f"/api/v1/jobs/{row['job_ref']}", "The job shows what is left to do for this order.")
        return None
    return None


def rules(kind: str, row: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    fn = _KINDS[kind]
    ok, why, acts = fn(row, _role(user))
    return {"editable": bool(ok), "locked_reason": None if ok else why, "actions": acts, "next_action": next_action(kind, row, user)}


def decorate(kind: str, rows: Any, user: Dict[str, Any]) -> None:
    """Adds editable, locked_reason, actions and next_action (the one best step, with its why) to each row in place. Purchase-order and job rows only get next_action.
    A row it cannot work out (odd shape) is left as it was."""
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            if kind in ("po", "job"):
                row["next_action"] = next_action(kind, row, user)
                continue
            row.update(rules(kind, row, user))
        except Exception:  # noqa: BLE001 - a list never fails because one row is odd
            row.setdefault("editable", False)
            row.setdefault("locked_reason", "Not available for this row.")
            row.setdefault("actions", [])
            row.setdefault("next_action", None)
