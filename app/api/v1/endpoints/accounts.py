"""Company pages: a list of customers, vendors and carriers, one company with its people, open work and plants, and a merged timeline; staff can log a call, note or meeting on a company. Prices and margins are for managers and administrators."""
from typing import Any, Dict

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.security import require_operator
from app.services import accounts as svc

router = APIRouter()


def _fail(exc: svc.AccountError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("", summary="Companies: customers, vendors and carriers with their open orders, jobs and quotes")
def list_accounts(kind: str = Query("", max_length=10), q: str = Query("", max_length=100), limit: int = Query(200, ge=1, le=1000), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        from app.services import row_rules

        out = svc.listing(user, kind, q, limit)
        row_rules.decorate("record", out.get("items"), user)
        return out
    except svc.AccountError as exc:
        _fail(exc)


class NoteIn(BaseModel):
    kind: Literal["call", "note", "meeting"] = Field("note", description="call, note or meeting")
    text: str = Field(..., min_length=1, max_length=4000)
    when: Optional[str] = Field(None, description="When it happened, like 2026-12-05 or 2026-12-05T14:30; blank means now")


class NoteOut(BaseModel):
    id: int
    account_id: str
    name: str
    kind: str
    text: str
    when: str
    by: str
    message: str


@router.post("/{account_id}/notes", summary="Log a call, note or meeting on a company (staff). Typed text only; shown in the company timeline; nothing is sent", response_model=NoteOut)
def add_account_note(account_id: str, body: NoteIn, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.add_note(account_id, body.kind, body.text, body.when, user)
    except svc.AccountError as exc:
        _fail(exc)


@router.get("/{account_id}/timeline", summary="One company's timeline, newest first: emails, jobs, quotes, orders, shipments, notes, calls, and parts due for replacement per plant")
def account_timeline(account_id: str, limit: int = Query(50, ge=1, le=200), include_maybe: bool = Query(False, description="Also list mail that is only a maybe for this company"), kinds: str = Query("", max_length=120, description="Comma list to show only some kinds: email,job,quote,order,shipment,note,call,reorder"),
                     user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.timeline(account_id, user, limit, kinds, include_maybe)
    except svc.AccountError as exc:
        _fail(exc)


@router.get("/{account_id}", summary="One company: its people, open jobs and quotes, open orders, shipments and plants (prices only for managers)")
def account(account_id: str, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.detail(account_id, user)
    except svc.AccountError as exc:
        _fail(exc)
