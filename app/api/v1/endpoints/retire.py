"""Retire test and demo records (managers): hide them from the lists and the Sage export, reversibly and audited. Nothing is deleted."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

from app.core.security import require_manager
from app.services import retire as svc

router = APIRouter()


def _fail(exc: svc.RetireError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/candidates", summary="Records that look like tests or demos (a word like test, demo, sample in a number, name or subject); a person decides each one")
def candidates(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return svc.candidates()


@router.get("", summary="Everything retired so far, newest first, with who and why")
def retired(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return svc.retired_list()


@router.post("", summary="Retire a record: {kind: order|rfq|job, ref, reason}. It leaves the lists and the Sage export; nothing is deleted; reversible")
def retire(body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return svc.retire(str(body.get("kind") or ""), str(body.get("ref") or ""), body.get("reason"), user)
    except svc.RetireError as exc:
        _fail(exc)


@router.post("/undo", summary="Put a retired record back: {kind, ref}")
def undo(body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return svc.undo(str(body.get("kind") or ""), str(body.get("ref") or ""), user)
    except svc.RetireError as exc:
        _fail(exc)
