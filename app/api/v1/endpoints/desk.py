"""The desk helpers: today brief, reply snippets, bulk actions, quiet customers, hand-offs. Every outbound thing is a draft; nothing here sends."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.security import require_manager, require_operator, require_viewer
from app.services import bulk, customer_suggest, duplicates, vendor_list_add, handoffs, quiet_customers, snippets, today_brief

today_router = APIRouter()
snippets_router = APIRouter()
bulk_router = APIRouter()
quiet_router = APIRouter()
handoff_router = APIRouter()
duplicates_router = APIRouter()
vendor_list_router = APIRouter()
customers_router = APIRouter()


def _guard(fn):
    try:
        return fn()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\""))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:                                         # ActionError, SnippetError, HandoffError are plain-message ValueErrors
        raise HTTPException(status_code=422, detail=str(exc))


@today_router.get("/brief", summary="Three to five plain lines for my role, each with a count and a link or action; no money for operators or viewers. view=operator|secretary|manager (a manager's view only for managers)")
def brief(view: str = Query("", max_length=12), user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    return today_brief.build(user, view)


@snippets_router.get("", summary="Ready-made replies (the managers' templates) that can be filled from a job, request, purchase order or company")
def list_snippets(_user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return snippets.listing()


class SnippetDraft(BaseModel):
    kind: str = Field(..., max_length=12, description="job, rfq, po or company")
    ref: str = Field(..., max_length=80)
    audience: str = Field("customer", max_length=10, description="customer or vendor")
    to: str = Field("", max_length=320, description="optional: otherwise the address on file for the record")


@snippets_router.post("/{key}/draft", summary="Fill a snippet from a job, request or purchase order and queue it as a DRAFT for approval (customer-blind and vendor-blind; nothing is sent)")
def draft_snippet(key: str, body: SnippetDraft, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _guard(lambda: snippets.draft(key, body.kind, body.ref, body.audience, user, body.to))


class BulkRow(BaseModel):
    kind: str = Field(..., max_length=16, description="rfq or alert")
    ref: str = Field(..., max_length=80)
    version: Optional[str] = Field(None, max_length=40, description="the version the screen loaded; a changed row is refused, not overwritten")


class BulkBody(BaseModel):
    rows: List[BulkRow] = Field(..., min_length=1, max_length=50)
    to: Optional[str] = Field(None, max_length=320, description="for assign")
    hours: Optional[float] = Field(None, ge=0.1, le=720, description="for snooze (default 24)")
    reason: Optional[str] = Field(None, max_length=200, description="for close")


@bulk_router.post("/{action}", summary="Take, assign, snooze or close several rows at once. Each row is checked on its own (role, version) and audited; one failure never stops the others")
def bulk_action(action: str, body: BulkBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _guard(lambda: bulk.run(action, [r.model_dump() for r in body.rows], body.model_dump(exclude={"rows"}, exclude_none=True), user))


@quiet_router.get("", summary="Customers with a live quote who have gone quiet, longest first, with days since the last touch")
def quiet_list(min_days: int = Query(quiet_customers.QUIET_DAYS, ge=1, le=365), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    rows = quiet_customers.quiet(min_days)
    return {"count": len(rows), "min_days": min_days, "items": rows}


class ChaseBody(BaseModel):
    customer: str = Field(..., max_length=256)


@quiet_router.post("/chase", summary="Draft a friendly chase to a quiet customer's quote contact (a DRAFT for approval; nothing is sent)")
def quiet_chase(body: ChaseBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _guard(lambda: quiet_customers.chase_draft(body.customer, user))


class HandoffBody(BaseModel):
    to: str = Field(..., max_length=320)
    note: str = Field(..., min_length=1, max_length=1000)
    item_kind: str = Field("other", max_length=12, description="rfq, job, po, company or other")
    item_ref: str = Field("", max_length=120)


@handoff_router.post("", summary="Hand something to a colleague with a note: shown on their Today brief and audited; nothing is emailed")
def create_handoff(body: HandoffBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _guard(lambda: handoffs.create(body.to, body.note, user, body.item_kind, body.item_ref))


@handoff_router.get("", summary="Hand-offs addressed to me")
def my_handoffs(unread_only: bool = True, user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    rows = handoffs.for_me(user, unread_only)
    return {"count": len(rows), "items": rows}


@handoff_router.post("/{hid}/read", summary="Mark one of my hand-offs as read")
def read_handoff(hid: int, user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    return _guard(lambda: handoffs.mark_read(hid, user))


class DupBody(BaseModel):
    kind: str = Field(..., description="customer | vendor | contact | lead | rfq | po")
    name: Optional[str] = Field(None, max_length=256)
    email: Optional[str] = Field(None, max_length=320)
    phone: Optional[str] = Field(None, max_length=60)
    company: Optional[str] = Field(None, max_length=256)
    customer: Optional[str] = Field(None, max_length=256)
    contact_email: Optional[str] = Field(None, max_length=320)
    subject: Optional[str] = Field(None, max_length=512)
    po_number: Optional[str] = Field(None, max_length=64)
    vendor: Optional[str] = Field(None, max_length=256)
    job: Optional[str] = Field(None, max_length=64)


@duplicates_router.post("/check", summary="Before adding: does this look like something already on file? Candidates only, never merges; staff only, no money")
def check_duplicates(body: DupBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    data = body.model_dump(exclude={"kind"}, exclude_none=True) if hasattr(body, "model_dump") else body.dict(exclude={"kind"}, exclude_none=True)
    try:
        return duplicates.check(body.kind, data)
    except duplicates.DuplicateError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class VendorListBody(BaseModel):
    name: str = Field(..., max_length=120)
    email: str = Field("", max_length=254)
    confirm: bool = False
    version: Optional[str] = Field(None, max_length=24)
    vendor_job_id: Optional[int] = None
    kind: Optional[str] = Field(None, max_length=24)


@vendor_list_router.post("/add", summary="Add a vendor that is not on the vendor list (or give a listed one its address). A manager; preview first, then confirm with the preview's version; nothing is sent")
def add_to_vendor_list(body: VendorListBody, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return vendor_list_add.add(body.name, body.email, user, body.confirm, body.version, body.vendor_job_id, body.kind)
    except vendor_list_add.VendorAddError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@customers_router.get("/suggest", summary="Customer names for typing: accounts, aliases, and customers that exist only on quote requests or jobs, each with where it was found (staff only, no money)")
def suggest_customers(q: str = Query("", max_length=100), limit: int = Query(8, ge=1, le=20), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return customer_suggest.suggest(q, limit)


class PromoteBody(BaseModel):
    name: str = Field(..., max_length=120)
    email: str = Field("", max_length=254)
    confirm: bool = False
    version: Optional[str] = Field(None, max_length=24)


@customers_router.post("/promote", summary="Add a customer that so far exists only on quote requests or jobs to Contacts. A manager; preview first, then confirm with the preview's version")
def promote_customer(body: PromoteBody, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return customer_suggest.promote(body.name, body.email, user, body.confirm, body.version)
    except customer_suggest.CustomerError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class QuoteContactBody(BaseModel):
    company: str = Field(..., max_length=256)
    name: str = Field(..., max_length=256)
    email: str = Field(..., max_length=254)
    phone: str = Field("", max_length=60)
    confirm: bool = False
    version: Optional[str] = Field(None, max_length=24)


@customers_router.post("/quote-contact", summary="Give a customer a named person to write to about quotes (operator and up). Preview first, then confirm with the preview's version; the accounts address stays the invoice contact")
def add_quote_contact(body: QuoteContactBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return customer_suggest.add_quote_contact(body.company, body.name, body.email, body.phone, user, body.confirm, body.version)
    except customer_suggest.CustomerError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
