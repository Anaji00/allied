"""The defect, remake and credit log. Amounts are for managers; everyone on staff can log and read."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.core.security import require_operator
from app.services import quality_log as svc

router = APIRouter()


def _fail(exc: svc.QualityError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("", summary="The defect, remake and credit log, newest first (amounts only for managers)")
def listing(status: str = Query("", max_length=10), kind: str = Query("", max_length=10), vendor: str = Query("", max_length=60), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return svc.listing(user, status, kind, vendor)


@router.post("", summary="Log a defect, remake or credit: {kind, description, job?, order_ref?, vendor?, customer?, amount? (managers)}", status_code=201)
def add(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.add(body, user)
    except svc.QualityError as exc:
        _fail(exc)


@router.post("/{event_id}/close", summary="Close an entry with how it ended: {outcome}")
def close(event_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.close(event_id, body.get("outcome"), user)
    except svc.QualityError as exc:
        _fail(exc)
