"""Per-plant reorder reminders: the list, and a customer draft for one plant (waits for a person to send)."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.core.security import require_operator
from app.services import reorder_reminders as svc

router = APIRouter()


@router.get("/due", summary="Wear parts due for replacement soon, by customer and plant, soonest first")
def due(horizon_days: int = Query(svc.HORIZON_DAYS, ge=1, le=365), customer_id: str = Query("", max_length=64), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return svc.due(horizon_days, customer_id)


@router.post("/draft", summary="Make a reminder draft to the customer for one plant: {customer_id, plant, to, horizon_days?}; nothing is sent")
def draft(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.draft(str(body.get("customer_id") or ""), str(body.get("plant") or ""), body.get("to"), user, int(body.get("horizon_days") or svc.HORIZON_DAYS))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
