"""Delivered work that has not been invoiced, and cash in against cash out per job. Read only."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.security import require_manager, require_operator
from app.services import billing_queue

router = APIRouter()


@router.get("/unbilled", summary="Delivered work with no invoice in the Sage file, oldest first (amounts for managers only)")
def unbilled(min_days: int = Query(0, ge=0, le=3650), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return billing_queue.unbilled(user, min_days)


@router.get("/cash", summary="Cash in (Sage file) against cash out (vendor payments) for each job (managers)")
def cash(job: str = Query("", max_length=24), limit: int = Query(200, ge=1, le=500), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return billing_queue.cash_by_job(user, job, limit)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
