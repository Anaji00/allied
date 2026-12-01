"""Company pages: a list of customers, vendors and carriers, one company with its people, open work and plants, and a merged timeline. Read only. Prices and margins are for managers and administrators."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.security import require_operator
from app.services import accounts as svc

router = APIRouter()


def _fail(exc: svc.AccountError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("", summary="Companies: customers, vendors and carriers with their open orders, jobs and quotes")
def list_accounts(kind: str = Query("", max_length=10), q: str = Query("", max_length=100), limit: int = Query(200, ge=1, le=1000), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.listing(user, kind, q, limit)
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
