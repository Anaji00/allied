"""Quotes with no answer: the list, and chase, close or keep, one quote at a time. A chase is a draft; nothing is sent or closed by itself."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.core.security import require_operator
from app.services import old_quotes as svc

router = APIRouter()


def _fail(exc: svc.QuoteChoiceError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/open", summary="Quotes sent and not answered for N days or more (default 30), oldest first; a kept quote stays out until its days are up")
def open_quotes(older_than_days: int = Query(30, ge=0, le=3650), include_kept: bool = Query(False), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return svc.open_quotes(older_than_days, include_kept, money=str(user.get("role") or "").upper() in ("MANAGER", "ADMIN"))


@router.post("/{rfq_id}/chase", summary="Make a follow-up draft to the customer for this quote ({note?}); waits for a person to send, nothing is sent")
def chase(rfq_id: int, body: Dict[str, Any] = Body(default={}), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.chase(rfq_id, body.get("note") if isinstance(body, dict) else None, user)
    except svc.QuoteChoiceError as exc:
        _fail(exc)


@router.post("/{rfq_id}/close", summary="Close this quote as lost, with a reason ({reason}); the outcome is recorded")
def close(rfq_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.close(rfq_id, body.get("reason"), user)
    except svc.QuoteChoiceError as exc:
        _fail(exc)


@router.post("/{rfq_id}/keep", summary="Leave this quote for N more days ({days: 1-180, note?}); it comes back on the list afterwards")
def keep(rfq_id: int, body: Dict[str, Any] = Body(default={}), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.keep(rfq_id, body.get("days") if isinstance(body, dict) else None, body.get("note") if isinstance(body, dict) else None, user)
    except svc.QuoteChoiceError as exc:
        _fail(exc)
