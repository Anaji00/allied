"""Money owed in one place, for managers and administrators."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, Query

from app.core.security import require_manager
from app.services import money_owed

router = APIRouter()


@router.get("/owed", summary="Money owed in one place (managers and administrators): what customers owe us and what we owe vendors, with due this week, overdue and a link for each; per currency, reading only")
def owed(limit: int = Query(50, ge=1, le=200), _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return money_owed.summary(limit=limit)
