"""Follow-ups for Karissa: what is waiting after a delivery, and a draft to chase it. Read only and drafts; nothing is sent."""
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, UploadFile

from app.core.security import require_operator
from app.services import follow_ups as svc

router = APIRouter()


@router.get("/logistics", summary="Delivered shipments still waiting on proof of delivery, the freight invoice, or the destination inland freight, oldest first")
def logistics(_user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return svc.listing()


@router.get("/vendor-asks", summary="Open vendor questions: vendors who wrote back with a question and are waiting for an answer, oldest first, each with the vendor job id for POST /ai/vendor-reply-draft; read only")
def vendor_asks(limit: int = Query(100, ge=1, le=500), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import vendor_asks as va

    return va.open_asks(limit)


@router.post("/logistics/{shipment_id}/draft", summary="A draft email to the forwarder asking for the proof of delivery or the freight invoice ({kind: pod|freight_invoice, to}); waits for a person, nothing is sent")
def draft(shipment_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return svc.draft(shipment_id, body.get("kind"), body.get("to"), user)
    except svc.FollowUpError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/logistics/{shipment_id}/file", summary="File a delivery paper you have (proof of delivery or the freight invoice) on the shipment; the chase row clears. {kind: pod|freight_invoice} with the file")
async def file_paper(shipment_id: int, kind: str = Form(...), file: UploadFile = File(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    data = await file.read(25 * 1024 * 1024 + 1)
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="That file is over 25 MB.")
    try:
        return svc.file_paper(shipment_id, kind, file.filename or "document", data, user)
    except svc.FollowUpError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/logistics/{shipment_id}/mail", summary="Recent incoming emails that mention this shipment (where its delivery paper probably is); attachments are not kept, so download the paper and file it")
def shipment_mail(shipment_id: int, _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return {"mail": svc.mail_for(shipment_id)}
    except svc.FollowUpError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
