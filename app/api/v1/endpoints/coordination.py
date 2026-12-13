"""Projects and milestones (from monday), design-doc submissions, shipments, vendor jobs, RFQs, alerts."""

import json
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse

from app.core.audit import audit_log
from pydantic import BaseModel, Field

from app.api.v1.view_models import Scorecard, ShipmentList, ShipmentRow, SinceOut
from app.config import settings
from app.core.database import SessionLocal
from app.core.security import require_admin, require_manager, require_operator, require_viewer
from app.models.db_models import StaffContactDB
from app.services.coordination import notify as alerts
from app.services.coordination import projects, rfqs, schedule, shipments, vendors

projects_router = APIRouter()
shipments_router = APIRouter()
alerts_router = APIRouter()
vendors_router = APIRouter()
rfqs_router = APIRouter()
autopilot_router = APIRouter()
boards_router = APIRouter()


def _fail(exc: Exception):
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, PermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise exc


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


@projects_router.get("", summary="Projects and milestones from monday, with where each stands")
def project_overview(_user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    data = projects.overview()
    data["last_sync"] = schedule.coordination_worker.last.get("sync")
    return data


@projects_router.post("/sync", summary="Read the monday projects board now")
def sync_now(_user: dict = Depends(require_operator)):
    try:
        return projects.sync_projects()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Could not read monday: {exc}")


_MAX_FILES = 20


def _read_capped(f: UploadFile) -> bytes:
    """Reads one upload, stopping just past the size limit instead of holding all of it."""
    limit = settings.SUBMISSION_MAX_MB * 1024 * 1024
    data = f.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"{f.filename} is larger than {settings.SUBMISSION_MAX_MB} MB.")
    return data


# A plain def: FastAPI runs it in a worker thread, so file writes and the
# monday call do not hold up every other request.
@projects_router.post("/milestones/{item_id}/submissions", summary="Submit design documents for a milestone")
def submit_documents(
    item_id: str,
    files: List[UploadFile] = File(...),
    note: str = Form(""),
    template_id: str = Form(""),
    answers: str = Form("", description="The filled-in form, as JSON"),
    user: dict = Depends(require_operator),
):
    from app.services.coordination import forms

    if len(files) > _MAX_FILES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Attach at most {_MAX_FILES} files at once.")
    payload = [(f.filename or "document", _read_capped(f)) for f in files]
    if len(answers) > 100_000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The form answers are too large.")
    try:
        filled = json.loads(answers) if answers.strip() else {}
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The form answers weren't readable. Try again.")
    try:
        return projects.submit(item_id, payload, note, user, template_id, filled)
    except forms.FormError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"message": str(exc), "fields": exc.fields})
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


class ReviewBody(BaseModel):
    approve: bool
    note: str = ""


@projects_router.post("/submissions/{submission_id}/review", summary="Approve, or send back with changes")
def review_submission(submission_id: int, body: ReviewBody, user: dict = Depends(require_operator)):
    try:
        return projects.review(submission_id, body.approve, body.note, user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


@projects_router.get("/submissions/{submission_id}/files/{index}", summary="Download a submitted document")
def download(submission_id: int, index: int, _user: dict = Depends(require_viewer)):
    try:
        name, path = projects.submission_file(submission_id, index)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
    return FileResponse(path, filename=name)


# ---------------------------------------------------------------------------
# Shipments
# ---------------------------------------------------------------------------


@shipments_router.get("", summary="Shipments, with plain-language flags", response_model=ShipmentList, response_model_exclude_unset=True)
def list_shipments(include_finished: bool = True, _user: dict = Depends(require_viewer)):
    from app.services import row_rules

    rows = shipments.list_shipments(include_finished)
    row_rules.decorate("shipment", rows, _user)                                              # editable, locked_reason and actions, by this person's role
    return {"statuses": shipments.STATUSES, "shipments": rows}


class ShipmentIn(BaseModel):
    forwarder: Optional[str] = None
    mode: Literal["SEA", "AIR", "TRUCK"] = "SEA"
    reference: Optional[str] = None
    container_no: Optional[str] = None
    awb: Optional[str] = None
    carrier: Optional[str] = None
    origin: Optional[str] = None
    destination: Optional[str] = None
    etd: Optional[str] = Field(None, description="YYYY-MM-DD")
    eta: Optional[str] = Field(None, description="YYYY-MM-DD")
    free_time_ends: Optional[str] = Field(None, description="Last free day at the port, YYYY-MM-DD")
    status: str = "BOOKED"
    owner_email: Optional[str] = None
    project_item_id: Optional[str] = None
    order: Optional[str] = Field(None, max_length=40, description="The sales order this shipment is for (from GET /shipments/orders). It sets the reference to the order's vendor PO, \"PO 1234\", when no reference is given")
    order_vendor: Optional[str] = Field(None, max_length=120, description="Which vendor's PO, when the order has several")


@shipments_router.get("/orders", summary="Orders a shipment can be tied to (the 'which order' picker): each with its vendor POs and the reference to use; no money", response_model=None)
def shipment_orders(q: str = Query("", max_length=80), limit: int = Query(20, ge=1, le=50), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return {"orders": shipments.pickable_orders(q, limit)}


@shipments_router.post("", summary="Add a shipment", response_model=ShipmentRow, response_model_exclude_unset=True)
def add_shipment(body: ShipmentIn, user: dict = Depends(require_operator)):
    try:
        data = body.model_dump()
        order, vendor = data.pop("order", None), data.pop("order_vendor", None)
        if order:
            ref = shipments.reference_for_order(order, vendor)
            data["reference"] = data.get("reference") or ref
        return shipments.create(data, user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


class ShipmentUpdate(BaseModel):
    status: Optional[str] = None
    eta: Optional[str] = None
    etd: Optional[str] = None
    free_time_ends: Optional[str] = None
    note: Optional[str] = None
    owner_email: Optional[str] = None
    forwarder: Optional[str] = None


@shipments_router.patch("/{shipment_id}", summary="Record a status or date change", response_model=ShipmentRow, response_model_exclude_unset=True)
def update_shipment(shipment_id: int, body: ShipmentUpdate, user: dict = Depends(require_operator)):
    try:
        return shipments.update(shipment_id, body.model_dump(exclude_none=True), user.get("email", "unknown"))
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


class ForwarderEmail(BaseModel):
    sender: str = ""
    subject: str = ""
    body: str = Field(..., min_length=1)


class FreightRfqDraftBody(BaseModel):
    forwarder_email: str = Field(..., max_length=254)
    po_id: Optional[int] = None
    text: str = Field("", max_length=100000, description="The vendor quote's text, if it is not a file of the PO")
    quote_file_id: Optional[int] = Field(None, description="A file attached to this PO's job (the vendor's quote)")
    origin: str = Field("", max_length=120)
    destination: str = Field("", max_length=120)


@shipments_router.post("/freight-rfq-draft", summary="Draft a freight quote request to the forwarder from a vendor quote's weights and dimensions; blanks are left and listed; names no customer; nothing is sent")
def freight_rfq_draft(body: FreightRfqDraftBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import landed_cost as lc

    try:
        return lc.freight_rfq_from_po(body.po_id, body.text, body.quote_file_id, body.forwarder_email, body.origin, body.destination, user)
    except lc.CostError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


class ForwarderHandoffBody(BaseModel):
    po_id: int
    forwarder_email: str = Field(..., max_length=254)
    note: str = Field("", max_length=500)


@shipments_router.post("/forwarder-handoff-draft", summary="After the photos are approved (Gate 2): a draft to the forwarder with the PO number, which vendor has the goods and Allied's packing list; waits for a person, nothing is sent; blocked until Gate 2 is passed")
def forwarder_handoff_draft(body: ForwarderHandoffBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import follow_ups

    try:
        return follow_ups.handoff_draft(body.po_id, body.forwarder_email, body.note, user)
    except follow_ups.FollowUpError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@shipments_router.post("/forwarder-email", summary="Read a forwarder's status email into its shipment")
def forwarder_email(body: ForwarderEmail, user: dict = Depends(require_operator)):
    return shipments.ingest_forwarder_email(body.sender, body.subject, body.body, actor=user.get("email", "system"))


# ---------------------------------------------------------------------------
# Vendor jobs
# ---------------------------------------------------------------------------


@vendors_router.get("", summary="Vendor jobs, whether each still lets its project finish on time, and vendor scores")
def vendor_overview(include_shipped: bool = False, _user: dict = Depends(require_viewer)):
    data = vendors.overview(include_shipped=include_shipped)
    data["last_sync"] = schedule.coordination_worker.last.get("vendor_sync")
    from app.services import accounts

    try:
        ids = accounts.vendor_account_ids()
    except Exception:  # noqa: BLE001 - links are a convenience: the board must load without them
        ids = {}
    for row in list(data.get("jobs") or []) + list(data.get("vendors") or []):
        row["account_id"] = accounts.account_for(row.get("vendor"), ids)                    # the company page of this vendor, or null when it is not on the vendor list
    from app.services import row_rules, sailing_view

    sailing_view.decorate_vendor_jobs(data.get("jobs"))

    row_rules.decorate("vendor_job", data.get("jobs"), _user)                               # editable, locked_reason and actions, by this person's role
    return data


@vendors_router.post("/sync", summary="Read the monday vendor board now")
def vendor_sync(_user: dict = Depends(require_operator)):
    try:
        return vendors.sync_vendor_board()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Could not read monday: {exc}")


class VendorJobIn(BaseModel):
    vendor: Optional[str] = None
    description: Optional[str] = None
    project_item_id: Optional[str] = None
    po_number: Optional[str] = None
    owner_email: Optional[str] = None
    status: Optional[str] = None
    mode: Optional[Literal["SEA", "AIR", "TRUCK"]] = None
    ordered_on: Optional[str] = Field(None, description="PO placed, YYYY-MM-DD")
    requested_on: Optional[str] = Field(None, description="Ship date Allied asked for")
    acknowledged_on: Optional[str] = Field(None, description="Vendor confirmed the PO")
    quoted_lead_days: Optional[int] = Field(None, ge=0, le=730)
    follow_up_days: Optional[int] = Field(None, ge=0, le=365,
                                          description="Days after the PO before the vendor is followed up; 0 = the usual wait")
    promised_on: Optional[str] = Field(None, description="Vendor's promised ship date")
    shipped_on: Optional[str] = Field(None, description="Actually shipped")
    need_by: Optional[str] = Field(None, description="Override the ship-by date worked out from the project")
    note: Optional[str] = None


@vendors_router.post("", summary="Add a vendor job")
def add_vendor_job(body: VendorJobIn, user: dict = Depends(require_operator)):
    if not (body.vendor or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Say which vendor this order is with.")
    try:
        return vendors.create(body.model_dump(exclude_none=True), user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


@vendors_router.get("/match", summary="Vendors on the master list that look like a typed name (same first word, close spelling or same email domain), best first, for a picker; read only")
def vendor_match(name: str = Query(..., min_length=1, max_length=200), limit: int = Query(5, ge=1, le=20), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import master_vendors

    exact = master_vendors.get(name)
    return {"name": name, "exact": bool(exact), "vendor_id": (exact or {}).get("vendor_id"), "suggestions": master_vendors.suggest(name, limit)}


@vendors_router.get("/contacts", summary="Everyone we can email at one vendor (the vendor list's main address first, then saved contacts), for a picker; read only. Changing the main address stays a manager edit on the vendor record")
def vendor_contacts(name: str = Query(..., min_length=1, max_length=200), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import master_vendors

    row = master_vendors.get(name)
    found = master_vendors.contacts(name)
    return {"name": name, "vendor_id": (row or {}).get("vendor_id"), "vendor_name": (row or {}).get("vendor_name"), "contacts": found, "count": len(found), "choose": len(found) > 1}


@vendors_router.get("/link-suggestions", summary="Orders with no drawing linked, and the drawing jobs each likely belongs to")
def vendor_link_suggestions(_user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    return vendors.link_suggestions()


@vendors_router.patch("/{job_id}", summary="Record a vendor date or detail")
def update_vendor_job(job_id: int, body: VendorJobIn, user: dict = Depends(require_operator)):
    try:
        return vendors.update(job_id, body.model_dump(exclude_none=True), user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


# ---------------------------------------------------------------------------
# RFQs
# ---------------------------------------------------------------------------


@rfqs_router.get("", summary="Customer RFQs with their quote deadlines")
def rfq_list(open_only: bool = True, mine: bool = False, user: dict = Depends(require_viewer)):
    from app.services import row_rules

    rows = rfqs.list_rfqs(open_only, user.get("email") if mine else None)
    row_rules.decorate("rfq", rows, user)                                                    # editable, locked_reason and actions, by this person's role
    from app.services import quiet_customers

    quiet_customers.annotate(rows)                                                           # days_since_last_touch for the customer on each row
    return {"rfqs": rows,
            "metrics": rfqs.metrics(), "statuses": rfqs.STATUSES,
            "targets": {"ack_hours": settings.RFQ_ACK_BUSINESS_HOURS, "simple_days": settings.RFQ_QUOTE_DAYS_SIMPLE,
                        "standard_days": settings.RFQ_QUOTE_DAYS_STANDARD, "complex_days": settings.RFQ_QUOTE_DAYS_COMPLEX}}


# The customer's own request form. It needs no login (a customer has none), so it is
# held to a shared token, a honeypot field and a per-address hourly limit.
_form_hits: Dict[str, List[float]] = {}


class RfqForm(BaseModel):
    company: str = Field(..., min_length=1, max_length=200)
    name: str = Field("", max_length=120)
    email: str = Field(..., min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str = Field("", max_length=40)
    subject: str = Field(..., min_length=1, max_length=300)
    details: str = Field("", max_length=8000)
    quantity: str = Field("", max_length=100)
    needed_by: Optional[str] = Field(None, max_length=40)
    website: str = Field("", max_length=200, description="Leave empty (a trap for bots)")


def _form_open(token: Optional[str]) -> None:
    import hmac

    if not settings.RFQ_FORM_TOKEN:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The request form is switched off.")
    if not token or not hmac.compare_digest(token.encode(), settings.RFQ_FORM_TOKEN.encode()):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This form link is not valid.")


def _client(request: Request) -> str:
    """The customer's address. Requests come through the app's own proxies (Caddy for https,
    then the frontend), each adding the address it saw to the end of X-Forwarded-For. Reading
    from the end and stepping past our proxies (Docker's private network, loopback) gives the
    first address a proxy of ours saw; anything further left was written by the sender and
    could be faked."""
    import ipaddress

    hops = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    for hop in reversed(hops):
        try:
            ip = ipaddress.ip_address(hop)
        except ValueError:
            return hop[:64]
        if not (ip.is_loopback or ip in ipaddress.ip_network("172.16.0.0/12")):
            return hop[:64]
    return (hops[0] if hops else (request.client.host if request.client else "unknown"))[:64]


@rfqs_router.get("/form", summary="The customer request form's fields (send the form token as X-Form-Token)")
def rfq_form_fields(request: Request) -> Dict[str, Any]:
    _form_open(request.headers.get("x-form-token"))
    return {"fields": [{"name": n, "required": f.is_required(), "max_length": next(
        (m.max_length for m in f.metadata if hasattr(m, "max_length")), None)}
        for n, f in RfqForm.model_fields.items() if n != "website"]}


@rfqs_router.post("/form", summary="A customer sends a request for quote", status_code=status.HTTP_201_CREATED)
def rfq_form_submit(body: RfqForm, request: Request) -> Dict[str, Any]:
    import time as _time

    # The token comes in a header only: a ?token= in the URL would be written to every access log.
    _form_open(request.headers.get("x-form-token"))
    if body.website:  # a person never fills the hidden field; answer as if it worked
        return {"received": True, "reference": None}
    who = _client(request)
    now = _time.monotonic()
    for key in [k for k, v in _form_hits.items() if not v or now - v[-1] >= 3600]:
        del _form_hits[key]  # an address quiet for an hour is forgotten
    for key, cap in ((who, settings.RFQ_FORM_PER_HOUR), ("*", settings.RFQ_FORM_PER_HOUR * 10)):
        hits = [t for t in _form_hits.get(key, []) if now - t < 3600]
        if len(hits) >= cap:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many requests; please email us instead.")
        _form_hits[key] = hits
    for key in (who, "*"):
        _form_hits[key].append(now)
    contact = " ".join(x for x in (body.name, body.phone) if x)
    lines = [body.details.strip(), f"Quantity: {body.quantity}" if body.quantity else "",
             f"Needed by: {body.needed_by}" if body.needed_by else "", f"Contact: {contact}" if contact else ""]
    try:
        out = rfqs.create({"customer": body.company, "contact_email": body.email, "subject": " ".join(str(body.subject or "").split()),
                           "summary": "\n".join(x for x in lines if x)[:4000]},
                          {"email": "rfq-form@allied", "role": "SYSTEM"}, source="form")
    except ValueError as exc:
        _fail(exc)
    return {"received": True, "reference": out["number"]}


@rfqs_router.get("/{rfq_id}", summary="One RFQ with its history")
def rfq_detail(rfq_id: str, _user: dict = Depends(require_viewer)):
    try:
        return rfqs.get(rfq_id)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


class RfqItemIn(BaseModel):
    description: str = Field(..., min_length=1, max_length=500)
    quantity: Optional[float] = Field(None, ge=0, le=1_000_000)
    unit: Optional[str] = Field(None, max_length=20)
    revision: Optional[str] = Field(None, max_length=20)


class RfqIn(BaseModel):
    customer: str = ""
    contact_email: Optional[str] = None
    subject: str = ""
    summary: Optional[str] = None
    complexity: Literal["SIMPLE", "STANDARD", "COMPLEX"] = "STANDARD"
    owner_email: Optional[str] = None
    received_at: Optional[datetime] = None
    notes: Optional[str] = None
    items: List[RfqItemIn] = Field(default_factory=list, max_length=100, description="What is asked for: description, quantity, unit. A new purchase order starts with these lines.")
    vendor: Optional[str] = Field(None, max_length=256, description="The vendor(s) asked to price it, comma separated")


@rfqs_router.post("", summary="Log an RFQ")
def add_rfq(body: RfqIn, user: dict = Depends(require_operator)):
    try:
        data = body.model_dump(exclude_none=True)
        data["items"] = [{k: v for k, v in i.items() if v is not None} for i in data.get("items", [])]
        return rfqs.create(data, user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


@rfqs_router.post("/{rfq_id}/take-and-reply", summary="Take a quote request and get a draft reply to the customer in one call (draft only: nothing is sent)")
def take_and_reply(rfq_id: str, user: dict = Depends(require_operator)):
    from app.services import take_and_reply as tr

    try:
        return tr.rfq(rfq_id, user)
    except tr.Taken as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


class RfqUpdate(BaseModel):
    status: Optional[str] = None
    reason: Optional[str] = None
    owner_email: Optional[str] = None
    vendor: Optional[str] = None
    complexity: Optional[Literal["SIMPLE", "STANDARD", "COMPLEX"]] = None
    quote_number: Optional[str] = None
    quote_amount: Optional[str] = None
    quote_currency: Optional[str] = None
    note: Optional[str] = None
    items: Optional[List[RfqItemIn]] = Field(None, max_length=100, description="Replace what is asked for (description, quantity, unit) while the request is open")


@rfqs_router.patch("/{rfq_id}", summary="Move an RFQ along, assign it, or record the quote")
def update_rfq(rfq_id: str, body: RfqUpdate, user: dict = Depends(require_operator)):
    try:
        changes = body.model_dump(exclude_none=True)
        if "items" in changes:
            changes["items"] = [{k: v for k, v in i.items() if v is not None} for i in changes["items"]]
        return rfqs.update(rfq_id, changes, user)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


@alerts_router.get("", summary="My alerts (managers can see everyone's)")
def my_alerts(
    open_only: bool = False,
    everyone: bool = False,
    limit: int = Query(100, ge=1, le=500),
    user: dict = Depends(require_viewer),
):
    see_all = everyone and user.get("role") in ("ADMIN", "MANAGER")
    items = alerts.inbox(None if see_all else user.get("email"), open_only, limit)
    return {"items": items, "open": sum(1 for n in items if not n["acknowledged_at"]), "channels": alerts.channel_status()}


@alerts_router.get("/rollup", summary="My open alerts as a few groups (count, worst, oldest, first few), instead of one long list")
def alert_rollup(everyone: bool = False, user: dict = Depends(require_viewer)):
    see_all = everyone and user.get("role") in ("ADMIN", "MANAGER")
    return alerts.rollup(None if see_all else user.get("email"))


@alerts_router.post("/rollup/acknowledge", summary="Mark every open alert in one group as handled")
def alert_rollup_ack(body: Dict[str, Any] = Body(...), user: dict = Depends(require_viewer)):
    group = str(body.get("group") or "")
    if not group:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose which group of alerts to close.")
    return {"acknowledged": alerts.acknowledge_group(group, user.get("email", "unknown"), any_alert=user.get("role") in ("ADMIN", "MANAGER"))}


@alerts_router.post("/{notification_id}/acknowledge", summary="Mark an alert as seen and handled")
def acknowledge(notification_id: int, user: dict = Depends(require_viewer)):
    result = alerts.acknowledge(notification_id, user.get("email", "unknown"),
                                any_alert=user.get("role") in ("ADMIN", "MANAGER"))
    if result == "missing":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That alert was not found; it may already be closed.")
    if result == "forbidden":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This alert was sent to someone else.")
    if result == "done":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That alert is already closed. Nothing more to do.")
    return {"acknowledged": notification_id}


def _alert_result(result: Any, ok: Any) -> Any:
    if result == "missing":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That alert was not found; it may already be closed.")
    if result == "forbidden":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This alert was sent to someone else.")
    if result == "done":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That alert is already closed. Nothing more to do.")
    if result == "bad":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="That time or person is not valid (a time in the next 30 days, or a real email address).")
    return ok


@alerts_router.post("/{notification_id}/snooze", summary="Hide an alert until a time (until, or hours from now; at most 30 days)")
def snooze_alert(notification_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_viewer)):
    until = None
    if body.get("until") not in (None, ""):
        try:
            until = datetime.fromisoformat(str(body["until"]).replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Give the time as a date and time, like 2026-11-20T09:00.")
    result = alerts.snooze(notification_id, user.get("email", "unknown"), until=until, hours=body.get("hours"),
                           any_alert=user.get("role") in ("ADMIN", "MANAGER"))
    return _alert_result(result, {"snoozed_until": result.isoformat() if hasattr(result, "isoformat") else None, "id": notification_id})


@alerts_router.post("/{notification_id}/assign", summary="Hand an alert to one person")
def assign_alert(notification_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_viewer)):
    to = str(body.get("email") or "")
    result = alerts.assign(notification_id, user.get("email", "unknown"), to, any_alert=user.get("role") in ("ADMIN", "MANAGER"))
    return _alert_result(result, {"assignee": to.strip().lower(), "id": notification_id})


class ContactIn(BaseModel):
    email: str
    name: str
    role_tag: Literal["leadership", "engineer", "operations", "staff"] = "staff"
    phone: Optional[str] = Field(None, description="E.164, e.g. +12055550100")
    channels: List[Literal["email", "sms", "push"]] = ["email"]
    daily_summary: bool = False
    active: bool = True


@alerts_router.get("/contacts", summary="Who gets told, and how")
def list_contacts(_user: dict = Depends(require_manager)):
    return {"contacts": list(alerts.contacts().values()), "channels": alerts.channel_status()}


@alerts_router.put("/contacts", summary="Add or update a person's alert settings")
def save_contact(body: ContactIn, _user: dict = Depends(require_admin)):
    with SessionLocal() as db:
        email = body.email.strip().lower()
        row = db.get(StaffContactDB, email) or StaffContactDB(email=email)
        for k, v in body.model_dump().items():
            setattr(row, k, v)
        row.email = email
        db.merge(row)
        db.commit()
    alerts.forget_contacts()  # the change applies to the next alert, not 30 seconds later
    return alerts.contacts().get(email)


@alerts_router.post("/contacts/person", summary="Add one person to the contact list and, with tell_about_late_work, put them on the daily summary of late work (a manager). {name, email, phone?, tell_about_late_work?}; nothing is sent, no login is made")
def add_contact_person(body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)):
    from app.services import people_admin

    try:
        return people_admin.add_person(body, user)
    except people_admin.PeopleError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


@alerts_router.patch("/contacts/{email}/channels", summary="Change which channels reach one person (email, sms, push), their phone and whether they get the late-work summary (a manager); the server-wide switches are in settings")
def change_contact_channels(email: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)):
    from app.services import people_admin

    try:
        return people_admin.set_channels(email, body, user)
    except people_admin.PeopleError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


@alerts_router.post("/contacts/paste", summary="Paste a list of people (one per line: Name <email>, an optional +phone) into the staff contact list (a manager). A preview unless commit is true; only people not yet listed are added, nobody listed is changed, nothing is sent, no login account is made")
def paste_contacts(body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)):
    from app.services import staff_paste

    try:
        commit = staff_paste.flag(body.get("commit"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        return staff_paste.paste(body.get("text"), commit, user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@alerts_router.post("/test", summary="Send myself a test alert on every channel I use")
def test_alert(severity: Literal["info", "warning", "critical"] = "warning", user: dict = Depends(require_viewer)):
    import time

    nid = alerts.notify(
        "test", f"test:{user.get('email')}:{time.time()}", "Test alert from Allied Operations",
        "If you can read this, alerts reach you. Nothing needs doing.", severity=severity,
        to=[user.get("email")], link="/alerts", wait=True,
    )
    mine = alerts.inbox(user.get("email"), limit=1) if nid else []
    return {"id": nid, "delivered": mine[0]["deliveries"] if mine else None}


@alerts_router.post("/test-for", summary="A manager sends a test alert to one named staff account, to check their phone or email reaches them")
def test_alert_for(body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)):
    import time

    email = str(body.get("email") or "").strip().lower()
    known = alerts.contacts().get(email)
    if not email or known is None:
        raise HTTPException(status_code=404, detail="That person is not on the staff contact list. Add them first.")
    if not known.get("active", True):
        raise HTTPException(status_code=409, detail="That person is switched off on the contact list, so no alert would reach them.")
    nid = alerts.notify("test", f"test:{email}:{time.time()}", "Test alert from Allied Operations",
                        f"{user.get('email')} sent this to check that alerts reach you. Nothing needs doing.", severity="info", to=[email], link="/alerts", wait=True)
    mine = alerts.inbox(email, limit=1) if nid else []
    audit_log(action="TEST_ALERT_SENT", resource_type="STAFF_CONTACT", resource_id=email, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="a test alert to check delivery")
    return {"id": nid, "to": email, "channels": known.get("channels"), "delivered": mine[0]["deliveries"] if mine else None}


@alerts_router.get("/summary", summary="Preview today's leadership summary")
def preview_summary(_user: dict = Depends(require_viewer)):
    return schedule.build_summary()


@alerts_router.post("/summary/send", summary="Send the leadership summary now")
def send_summary_now(_user: dict = Depends(require_manager)):
    return {"id": schedule.send_summary(force=True)}


@alerts_router.post("/check-now", summary="Run the behind-schedule checks now")
def check_now(_user: dict = Depends(require_operator)):
    return schedule.run_checks()


# ---------------------------------------------------------------------------
# Autopilot
# ---------------------------------------------------------------------------


@boards_router.get("", summary="The monday boards the app reads, and when each was last read")
def board_list(_user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    from app.services import jobs_board
    from app.services.coordination import boards

    return [jobs_board.listing_entry()] + boards.boards()


@boards_router.get("/status", summary="Is monday slow right now, when the boards were last read, and whether what is shown is a saved copy")
def board_status(_user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import boards

    return boards.status()


@boards_router.post("/{board_id}/items/{item_id}/owner", summary="Stage 'this person owns this item' for the next push to monday (nothing is sent)")
def stage_item_owner(board_id: str, item_id: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services.coordination import owners

    try:
        return {"staged": True, "change_id": owners.stage_owner_to_monday(board_id, item_id, str(body.get("email") or ""), user)}
    except LookupError as exc:
        _fail(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@boards_router.get("/{board_id}/summary", summary="One small record per item (drafts waiting, unread notes, problems, automations on, who holds the ball): one call for a whole board")
def board_summary(board_id: str, user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import board_health as bh

    try:
        return bh.summary(board_id, user.get("email", ""))
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/health", summary="What is wrong with the data on a board (no owner, no deadline, stale, duplicate PO) and what to do")
def board_health(board_id: str, _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services import jobs_board
    from app.services.coordination import board_health as bh

    if board_id == jobs_board.BOARD_ID:                        # the app's own jobs board has no monday data to check: an empty, valid answer (no monday call)
        return {"board_id": board_id, "label": "Jobs", "open_items": 0, "items_with_issues": 0, "clean_pct": 100, "counts": {}, "issues": []}
    try:
        return bh.health(board_id)
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/since", summary="What changed on a board since yesterday (or today, this week, 3d, a date): plain sentences, newest first; the app's own jobs board answers with an empty list", response_model=SinceOut, response_model_exclude_unset=True)
def board_since(board_id: str, since: str = Query("yesterday", max_length=30), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import jobs_board, my_day

    if board_id == jobs_board.BOARD_ID:                        # the virtual jobs board: nothing to list here (each job page has its own "what changed"); no monday call
        return {"kind": "board", "ref": board_id, "title": "Jobs", "since": since, "count": 0, "changes": [],
                "text": "Jobs are the app's own records: open a job to see what changed on it."}
    try:
        return my_day.since("board", board_id, since, user.get("role") in ("MANAGER", "ADMIN"))
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc).strip("'\""))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@boards_router.get("/available", summary="Every board in the monday account (a read), so any of them can be read into the app")
def boards_available(_user: dict = Depends(require_operator)) -> List[Dict[str, Any]]:
    from app.core.container import get_monday_client

    client = get_monday_client()
    if not client.live:
        return []
    data = client.execute_query("query { boards(limit: 100, state: active) { id name board_kind items_count } }")
    return [{"id": str(b["id"]), "name": b["name"], "items": b.get("items_count"), "kind": b.get("board_kind")}
            for b in ((data or {}).get("data") or {}).get("boards") or [] if not str(b["name"]).startswith("Subitems of")]


@boards_router.post("/{board_id}/refresh", summary="Read this board from monday into the app now (a read; nothing is written)")
def board_refresh(board_id: str, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services.coordination import boards

    if not board_id.isdigit() or len(board_id) > 20:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="board_id must be a board number.")
    return _reread(board_id)


def _reread(board_id: str) -> Dict[str, Any]:
    """A board the app already tracks keeps its own role and reader; it is read the same way as the hourly read."""
    from app.config import settings
    from app.services.coordination import autopilot, boards, projects, vendors

    if board_id == str(settings.MONDAY_VENDOR_BOARD_ID or ""):
        return vendors.sync_vendor_board()
    if board_id == str(settings.MONDAY_PROJECTS_BOARD_ID or ""):
        return projects.sync_projects()
    if board_id == str(settings.MONDAY_RFQ_BOARD_ID or ""):
        return autopilot.run("rfq_board")
    return boards.read_reference(board_id)


@boards_router.post("/{board_id}/items/{item_id}/changes", summary="Stage edits to cells of one item on this board (checked against its columns; nothing is sent)")
def board_edit(board_id: str, item_id: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import monday_push

    try:
        return {"staged": True, "change_id": monday_push.stage_edit(board_id, item_id, body.get("columns") or {}, user)}
    except LookupError as exc:
        _fail(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@boards_router.post("/{board_id}/items", summary="Stage a new row on this board (nothing is sent)")
def board_new_item(board_id: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import monday_push

    try:
        return {"staged": True, "change_id": monday_push.stage_new_item(board_id, str(body.get("item_name") or ""), body.get("fields") or {}, user)}
    except LookupError as exc:
        _fail(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@boards_router.post("/{board_id}/items/{item_id}/comments", summary="Stage a comment on an item of this board (nothing is sent)")
def board_comment(board_id: str, item_id: str, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import monday_push

    try:
        return {"staged": True, "change_id": monday_push.stage_comment(board_id, item_id, str(body.get("text") or ""), user)}
    except LookupError as exc:
        _fail(exc)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@boards_router.get("/{board_id}/pending", summary="This board's staged changes as a diff: what monday showed when each was made, what it shows now, what it would become")
def board_pending(board_id: str, _user: dict = Depends(require_operator)) -> List[Dict[str, Any]]:
    from app.services import monday_push

    return monday_push.preview(None, board_id)


@boards_router.get("/{board_id}", summary="A monday board exactly as monday shows it, with the app's view of each row")
def board_view(board_id: str, hide_done: bool = Query(False, description="Leave out finished items"),
               _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import boards

    from app.services import board_edit, jobs_board, organize

    if jobs_board.is_jobs(board_id):
        out = jobs_board.board_items()
        organize.annotate_board_rows(_user, board_id, out.get("items", []))
        return out
    try:
        view = boards.view(board_id, hide_done)
        working = board_edit.items_view(board_id)             # the pending new rows sit inside their group, like any row
        if any(r["pending"] for r in working):
            real = {str(i["id"]): i for i in view["items"]}
            view["items"] = [r if r["pending"] else real[str(r["id"])] for r in working if r["pending"] or str(r["id"]) in real]
            view["pending_rows"] = sum(1 for r in view["items"] if r.get("pending"))
        organize.annotate_board_rows(_user, board_id, view["items"])
        return view
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/activity", summary="What changed on a board (monday's activity log), newest first")
def board_activity(board_id: str, days: int = Query(7, ge=1, le=90), item_id: Optional[str] = None,
                   _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import activity

    try:
        return activity.feed(board_id, days, item_id)
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/status-times", summary="How long items spend in each status, and who is sitting longest")
def board_status_times(board_id: str, _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import activity, boards

    try:
        view = boards.view(board_id)
        return activity.status_times(board_id, view["status_column"], boards._done_labels(view["role"]))
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/dashboard", summary="monday's battery, workload and calendar for a board")
def board_dashboard(board_id: str, days_ahead: int = Query(30, ge=1, le=365), _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import activity

    try:
        return activity.dashboard(board_id, days_ahead)
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/timeline", summary="The board as Kanban lanes, Gantt bars and a calendar")
def board_timeline(board_id: str, hide_done: bool = True, start: Optional[str] = Query(None, max_length=10),
                   end: Optional[str] = Query(None, max_length=10), _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import activity

    try:
        return activity.timeline(board_id, hide_done, start, end)
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/items/{item_id}/updates", summary="An item's comments and files, read live from monday")
def item_updates(board_id: str, item_id: str, _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import activity
    from app.services.coordination.projects import _client

    client = _client()
    if not client.live:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="monday is in simulation; nothing is read.")
    try:
        return activity.updates(item_id, client)
    except LookupError as exc:
        _fail(exc)


@boards_router.get("/{board_id}/automations", summary="What runs on its own for this board, and the drafts each item is waiting on")
def board_automations(board_id: str, user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import board_automations as automations

    try:
        return automations.for_board(board_id, user)
    except LookupError as exc:
        _fail(exc)


class DraftNow(BaseModel):
    key: str = Field(..., max_length=200, description="The `key` of one of the item's `due` drafts")


@boards_router.post("/{board_id}/items/{item_id}/drafts", summary="Draft one item's message now, for a person to send or cancel")
def board_draft_now(board_id: str, item_id: str, body: DraftNow, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services.coordination import board_automations as automations

    try:
        return automations.draft_now(board_id, item_id, body.key)
    except LookupError as exc:
        _fail(exc)


class AutopilotRun(BaseModel):
    play: Optional[str] = None
    dry_run: bool = True  # say what would happen; a real run must ask for it


@autopilot_router.get("", summary="What the autopilot does on its own, each play's mode and last run")
def autopilot_status(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import autopilot

    return autopilot.status()


@autopilot_router.get("/events", summary="Recent events and what each reaction did")
def autopilot_events(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import events

    return events.status()


@autopilot_router.post("/run", summary="Run the autopilot now (a dry run unless dry_run is false)")
def autopilot_run(body: AutopilotRun, _user: dict = Depends(require_admin)) -> Dict[str, Any]:
    from app.services.coordination import autopilot

    try:
        return autopilot.run(body.play, dry_run=body.dry_run)
    except LookupError as exc:
        _fail(exc)


# ---------------------------------------------------------------------------
# Automation recipes ("when this happens, then do that"), people's own
# ---------------------------------------------------------------------------


class RecipeIn(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    board_role: Optional[Literal["projects", "vendors", "rfqs"]] = None
    trigger: Optional[Literal["status_is", "status_for", "date_within"]] = None
    column: Optional[str] = Field(None, max_length=120,
                                  description="date_within: the date column's id or title; status_for: the status label")
    value: Optional[str] = Field(None, max_length=120, description="status_is: the label; date_within: days")
    action: Optional[Literal["notify", "draft_email"]] = None
    recipients: Optional[str] = Field(None, max_length=500, description="owner, leadership, reviewers, or emails")
    email_to: Optional[str] = Field(None, max_length=200, description="draft_email: vendor, customer, or an address")
    subject: Optional[str] = Field(None, max_length=200)
    body: Optional[str] = Field(None, max_length=4000)
    mode: Optional[Literal["suggest", "auto"]] = None
    enabled: Optional[bool] = None


@autopilot_router.get("/recipes", summary="People's own automation recipes (each with board_role and board_id)")
def recipe_list(board_role: Optional[str] = None, _user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    from app.services.coordination import recipes

    return recipes.list_recipes(board_role)


@autopilot_router.get("/recipes/options", summary="Everything the rule form needs as choices: labels, dates, people, fields")
def recipe_options(board_role: str = Query(..., max_length=16), _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    try:
        return recipes.options(board_role)
    except ValueError as exc:
        _fail(exc)


@autopilot_router.post("/recipes/preview", summary="What a rule (saved or not) would act on today; nothing is saved or sent")
def recipe_preview(body: RecipeIn, _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    data = {"mode": "suggest", "name": "Preview", **body.model_dump(exclude_none=True)}
    try:
        clean = recipes._check(data)
    except ValueError as exc:
        _fail(exc)
    return {"description": recipes.describe(clean), "today": recipes.preview(clean)}


@autopilot_router.get("/gallery", summary="The automations gallery in one call: each ready-made automation with its title, what it would act on today, mode, last run, drafts waiting and failed")
def automations_gallery(_user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    from app.services.coordination import recipes

    return recipes.gallery()


@autopilot_router.get("/recipes/starters", summary="Allied's ready-made recipes, from what the boards show, each with why")
def recipe_starters(preview: bool = False, _user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    """preview=true adds `today`: the items each would act on now (nothing is saved or sent)."""
    from app.services.coordination import recipes

    return recipes.starters(with_preview=preview)


@autopilot_router.post("/recipes/starters/{slug}", summary="Add a ready-made recipe (recipients, mode etc. may be changed)",
                       status_code=status.HTTP_201_CREATED)
def recipe_add_starter(slug: str, body: RecipeIn, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    try:
        return recipes.add_starter(slug, body.model_dump(exclude_none=True), user)
    except (LookupError, ValueError) as exc:
        _fail(exc)


@autopilot_router.post("/recipes", summary="Add a recipe", status_code=status.HTTP_201_CREATED)
def recipe_add(body: RecipeIn, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    try:
        return recipes.create(body.model_dump(exclude_none=True), user)
    except ValueError as exc:
        _fail(exc)


@autopilot_router.patch("/recipes/{recipe_id}", summary="Change a recipe, or switch it on or off")
def recipe_update(recipe_id: int, body: RecipeIn, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    try:
        return recipes.update(recipe_id, body.model_dump(exclude_none=True), user)
    except (LookupError, ValueError) as exc:
        _fail(exc)


@autopilot_router.delete("/recipes/{recipe_id}", summary="Remove a recipe", status_code=status.HTTP_204_NO_CONTENT)
def recipe_delete(recipe_id: int, _user: dict = Depends(require_manager)) -> None:
    from app.services.coordination import recipes

    try:
        recipes.delete(recipe_id)
    except LookupError as exc:
        _fail(exc)


@autopilot_router.post("/recipes/run-dates", summary="Check the date recipes now (a dry run unless dry_run is false)")
def recipe_run_dates(dry_run: bool = True, _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import recipes

    return {"dry_run": dry_run, "did": recipes.run_dates(dry_run=dry_run)}


@autopilot_router.get("/scorecard", summary="How often people send or cancel each automation's drafts, with advice", response_model=Scorecard, response_model_exclude_unset=True)
def autopilot_scorecard(days: int = Query(90, ge=7, le=365), _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services.coordination import autopilot

    return autopilot.scorecard(days)
