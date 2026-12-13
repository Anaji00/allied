"""Quote sheets: the per-item cost and price sheet for a customer quote. Drafts and reads only; nothing is sent and nothing is written to Sage."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.security import require_operator
from app.services import customer_quote, quote_inputs, quote_sheets as svc
from app.services.quote_sheet import QuoteError

router = APIRouter()


def _fail(exc: QuoteError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


class TextBody(BaseModel):
    text: str = Field(..., max_length=60000)


class SheetBody(BaseModel):
    items: List[Dict[str, Any]] = Field(..., max_length=200)
    freight: Optional[Any] = None
    rfq_id: Optional[int] = None
    job_id: Optional[int] = None
    vendor_quote_ref: str = Field("", max_length=80)
    note: str = Field("", max_length=500)


class PickBody(BaseModel):
    item: int
    multiplier: Optional[str] = Field(None, max_length=12, description="One of the price options, or null to clear the pick")
    price: Optional[str] = Field(None, max_length=20, description="Optional: a final price for this item set by hand (needs a note)")
    note: Optional[str] = Field(None, max_length=200, description="Why the price was set by hand")


@router.post("/read-vendor-quote", summary="Read the item lines (description, quantity, unit price, amount) out of a vendor quote's text; every figure is a suggestion to confirm")
def read_vendor_quote(body: TextBody, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return quote_inputs.read_vendor_lines(body.text)


@router.post("/read-vendor-quote-ai", summary="An editable PROPOSAL of the vendor quote's items, freight, currency and lead time, read by the free AI with names and amounts masked (rules only when AI is off). Never saved; says where each figure came from")
def read_vendor_quote_ai(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import quote_ai

    sid = body.get("sheet_id")
    try:
        return quote_ai.read_vendor_quote(str(body.get("text") or "")[:60000], user, int(sid) if str(sid or "").isdigit() else None)
    except quote_ai.QuoteAiError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


@router.post("/{sheet_id}/forwarder-request", summary="A DRAFT to the freight forwarder with the items' weights (no prices, no customer, no vendor name); a manager approves it, nothing is sent. Body {to, note?}")
def forwarder_request(sheet_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import quote_ai

    try:
        return quote_ai.forwarder_request(sheet_id, body.get("to"), user, body.get("note"))
    except quote_ai.QuoteAiError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


@router.post("/read-request", summary="What a customer's request says it wants, read by rules only: item lines to confirm, or `nothing_to_read` (type the items in) for a bare inquiry or drawings. Body {text, attachments?:[{name, text}]}; nothing is saved")
def read_request(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import quote_ai

    return quote_ai.read_request(str(body.get("text") or ""), body.get("attachments"), user)


@router.post("/read-freight", summary="Read the forwarder's quoted freight amount out of a reply; chosen only when it is the only one or the only total, else the candidates are listed")
def read_freight(body: TextBody, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return quote_inputs.read_freight(body.text)


@router.get("/prefill/{rfq_id}", summary="The request's items as the start of a sheet (description and quantity; costs left blank)")
def prefill(rfq_id: int, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.prefill(rfq_id)
    except QuoteError as exc:
        _fail(exc)


@router.get("", summary="Quote sheets, newest first, for a job or request (the cost total only for people who may see it)")
def list_sheets(job_id: Optional[int] = Query(None), rfq_id: Optional[int] = Query(None), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return {"sheets": svc.list_sheets(job_id, rfq_id, user)}


@router.post("", summary="Save a quote sheet: items with their vendor cost, the shipment's freight, and the formula's three price options per item", status_code=201)
def create(body: SheetBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.create(body.model_dump(), user)
    except QuoteError as exc:
        _fail(exc)


@router.get("/{sheet_id}", summary="One quote sheet. Cost, tariff, freight and prices are null unless you are an approver, manager or administrator")
def one(sheet_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.view(sheet_id, user)
    except QuoteError as exc:
        _fail(exc)


@router.put("/{sheet_id}", summary="Change the items, freight or note of a draft sheet (picks are cleared when the prices change)")
def update(sheet_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.update(sheet_id, {k: body[k] for k in ("items", "freight", "note", "vendor_quote_ref") if k in body}, user)
    except QuoteError as exc:
        _fail(exc)


@router.patch("/{sheet_id}/items/{item}", summary="Change ONE item of a draft sheet (weight, freight override, quantity, cost, description, origin) and/or choose its markup; `version` from the sheet is required (428 missing, 409 stale)")
def patch_item(sheet_id: int, item: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.patch_item(sheet_id, item, body, user)
    except QuoteError as exc:
        _fail(exc)


@router.post("/{sheet_id}/confirm", summary="A person confirms the figures that were read from a document, against the document")
def confirm(sheet_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.confirm(sheet_id, user)
    except QuoteError as exc:
        _fail(exc)


@router.post("/{sheet_id}/pick", summary="Choose a price option for one item (quote approvers and administrators only; audited)")
def pick(sheet_id: int, body: PickBody, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.pick(sheet_id, body.item, body.multiplier, user, body.price, body.note)
    except QuoteError as exc:
        _fail(exc)


@router.post("/{sheet_id}/approve", summary="Approve the sheet once every item has a price (approvers and administrators only); it is then frozen")
def approve(sheet_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.approve(sheet_id, user)
    except QuoteError as exc:
        _fail(exc)


@router.post("/{sheet_id}/reopen", summary="A manager or administrator reopens an approved sheet, with a written reason (audited)")
def reopen(sheet_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.reopen(sheet_id, body.get("reason"), user)
    except QuoteError as exc:
        _fail(exc)


@router.get("/{sheet_id}/xlsx", summary="The sheet as an Excel workbook (approvers, managers and administrators)")
def xlsx(sheet_id: int, user: dict = Depends(require_operator)) -> Response:
    try:
        data = svc.xlsx(sheet_id, user)
    except QuoteError as exc:
        _fail(exc)
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="quote-sheet-{sheet_id}.xlsx"'})


@router.get("/{sheet_id}/quote.pdf", summary="The customer quote as a PDF (only once the sheet is approved): the chosen prices, never the vendor, cost, tariff, freight, tax or multipliers")
def quote_pdf(sheet_id: int, _user: dict = Depends(require_operator)) -> Response:
    try:
        data = customer_quote.pdf_bytes(sheet_id)
    except QuoteError as exc:
        _fail(exc)
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="quote-{sheet_id}.pdf"', "Cache-Control": "no-store"})


@router.post("/{sheet_id}/email-draft", summary="A draft email to the customer with the quote PDF attached; waits for a person to send, nothing is sent")
def quote_email_draft(sheet_id: int, body: Dict[str, Any] = Body(default={}), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return customer_quote.email_draft(sheet_id, body.get("to") if isinstance(body, dict) else None, user)
    except QuoteError as exc:
        _fail(exc)


@router.get("/{sheet_id}/sage-quote", summary="The approved quote in the order of Sage 50's Quotes screen (header and lines), staged for a person to type or import; nothing is written to Sage")
def sage_quote(sheet_id: int, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return customer_quote.sage_quote_rows(sheet_id)
    except QuoteError as exc:
        _fail(exc)


@router.get("/{sheet_id}/sage-quote.xlsx", summary="The same Sage quote as a paste-ready Excel sheet")
def sage_quote_xlsx(sheet_id: int, _user: dict = Depends(require_operator)) -> Response:
    try:
        data = customer_quote.sage_paste_xlsx(sheet_id)
    except QuoteError as exc:
        _fail(exc)
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="sage-quote-{sheet_id}.xlsx"'})


@router.get("/{sheet_id}/sage-quote-csv", summary="PREVIEW of the Sage quote import file (switched off by default; for Sage's sample company only): the banner, which template file was used, the rows and the CSV text")
def sage_quote_csv(sheet_id: int, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return customer_quote.sage_quote_csv(sheet_id)
    except QuoteError as exc:
        _fail(exc)


@router.get("/{sheet_id}/sage-quote.csv", summary="The Sage quote import file as a download named TEST-ONLY (switched off by default; Sage's sample company only; the Quote column is always TRUE)")
def sage_quote_csv_file(sheet_id: int, _user: dict = Depends(require_operator)) -> Response:
    try:
        out = customer_quote.sage_quote_csv(sheet_id)
    except QuoteError as exc:
        _fail(exc)
    return Response(content=out["csv"], media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{out["file_name"]}"', "X-Warning": out["banner"].replace("'", ""), "X-Template-Used": out["template_used"], "Cache-Control": "no-store"})
