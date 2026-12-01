"""Ask vendors for a price: one draft per vendor for a job. Nothing is sent; each waits for a person."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

from app.core.security import require_operator
from app.services import vendor_price_request as svc
from app.services.coordination import jobs

router = APIRouter()


@router.get("/shipping-template", summary="Whether Allied's shipping-instructions wording for vendors has been added yet")
def template(_user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return svc.shipping_template()


@router.post("", summary="Make a 'please quote' draft for each vendor: {job, vendors: [{vendor, email}], note?}; nothing is sent")
def ask(body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.drafts(body.get("job"), body.get("vendors"), body.get("note"), user)
    except jobs.JobError as exc:
        raise HTTPException(status_code=getattr(exc, "status", 404), detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
