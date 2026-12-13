"""Purchase orders to vendors: read, edit, approve (after the design is approved), PDF, email draft."""

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status

from app.core.security import require_manager, require_operator, require_viewer
from app.services.coordination import jobs, purchase_orders

router = APIRouter()


def _fail(exc: Exception):
    """Our own plain-language messages (JobError) and 404s are shown as they are; anything else becomes a fixed message, never raw text."""
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc).strip("'\""))
    if isinstance(exc, jobs.JobError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That request could not be processed. Check what was entered and try again.")


@router.get("", summary="Every purchase order once (the PO table, vendor lines and orders merged by PO number)")
def all_pos(q: str = Query("", max_length=80), vendor: str = Query("", max_length=80), status_text: str = Query("", alias="status", max_length=40),
            user: dict = Depends(require_viewer)) -> List[Dict[str, Any]]:
    from app.core.money_view import hide_pos

    rows = hide_pos(purchase_orders.unified(q, vendor, status_text, staff=user.get("role") in ("ADMIN", "MANAGER", "OPERATOR")), user)
    from app.services import row_rules

    row_rules.decorate("po", rows, user)                                                    # next_action: the one best step for this purchase order
    return rows


@router.get("/{po_id}", summary="One purchase order")
def one(po_id: int, _user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.core.money_view import hide_po

    try:
        out = hide_po(purchase_orders.get(po_id), _user)
        from app.services import row_rules

        row_rules.decorate("po", [out], _user)
        if str(_user.get("role") or "").upper() in ("MANAGER", "ADMIN"):                  # prices are money: managers and administrators only
            from app.services import price_memory

            try:
                out["price_check"] = price_memory.for_po(po_id)                           # last price per line from this vendor; lines well above it are flagged
            except Exception:  # noqa: BLE001 - the page works without it
                out["price_check"] = None
        return out
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


def _hide(po: Dict[str, Any], user: dict) -> Dict[str, Any]:
    from app.core.money_view import hide_po

    return hide_po(po, user)


@router.patch("/{po_id}", summary="Change lines, terms, ship via, good-thru or the vendor email until it is sent")
def change(po_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return _hide(purchase_orders.update(po_id, body, user), user)
    except (LookupError, jobs.JobError, ValueError, TypeError) as exc:
        _fail(exc)


@router.post("/{po_id}/approve", summary="A manager approves it (400 until the design is approved); the PO number is assigned now")
def approve(po_id: int, body: Optional[Dict[str, Any]] = Body(None), version: Optional[str] = Query(None, max_length=40), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import job_actions

    try:
        sent = version or (body or {}).get("version")
        if sent:
            job_actions.check(purchase_orders.get(po_id)["job_id"], sent)
        given = (body or {}).get("override_reason")
        if given is not None and not isinstance(given, str):
            raise HTTPException(status_code=400, detail="The reason must be written text.")
        return _hide(purchase_orders.approve(po_id, user, (given or "")[:300]), user)
    except job_actions.JobStale as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.get("/{po_id}/pdf", summary="The purchase order as a PDF in Allied's layout, with its prices (managers and administrators)")
def pdf(po_id: int, _user: dict = Depends(require_manager)) -> Response:
    try:
        raw = purchase_orders.get(po_id)["po_number"] or f"draft_{po_id}"
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw)).strip("_") or f"draft_{po_id}"
        return Response(purchase_orders.pdf(po_id), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="PO_{name}.pdf"'})
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


def _paper(po_id: int, destination: str, currency: str, user: Dict[str, Any] = None, prices: bool = True) -> Dict[str, Any]:
    from app.core.money_view import sees_po_money
    from app.services import import_paperwork

    try:
        info = import_paperwork.build(po_id, destination, currency)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)
    if user is not None and not sees_po_money(user):
        if prices:                                                                  # a document that prints the prices (the commercial invoice) is for managers and administrators
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The commercial invoice prints the purchase order's prices, so only a manager or an administrator can make it.")
        info = dict(info)
        info["total"] = None
        info["lines"] = [{**ln, "unit_cost": None, "amount": None} if isinstance(ln, dict) else ln for ln in info.get("lines") or []]            # an operator sees the facts, never the PO prices
    return info


@router.get("/{po_id}/import-paperwork", summary="What the customs invoice and packing list for goods coming in will say, and what is still missing (China and Canada origin; destination US or CA)")
def import_paperwork_facts(po_id: int, destination: str = Query("", max_length=2, description="US or CA; blank follows the shipment's route"), currency: str = Query("", max_length=3), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return _paper(po_id, destination, currency, _user, prices=False)


@router.get("/{po_id}/commercial-invoice.pdf", summary="The commercial invoice for the incoming goods as a PDF; marked INCOMPLETE while anything is missing")
def commercial_invoice(po_id: int, destination: str = Query("", max_length=2, description="US or CA; blank follows the shipment's route"), currency: str = Query("", max_length=3), _user: dict = Depends(require_operator)) -> Response:
    from app.services import import_paperwork

    info = _paper(po_id, destination, currency, _user)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(info["po_number"] or f"draft_{po_id}")).strip("_") or f"draft_{po_id}"
    return Response(import_paperwork.commercial_invoice_pdf(info), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="CI_{name}.pdf"'})


@router.get("/{po_id}/packing-list.pdf", summary="The packing list for the incoming goods as a PDF: no vendor name, no prices, no customer (it goes on the outside of a blind shipment)")
def packing_list(po_id: int, destination: str = Query("", max_length=2, description="US or CA; blank follows the shipment's route"), currency: str = Query("", max_length=3), _user: dict = Depends(require_operator)) -> Response:
    from app.services import import_paperwork

    info = _paper(po_id, destination, currency, _user, prices=False)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(info["po_number"] or f"draft_{po_id}")).strip("_") or f"draft_{po_id}"
    return Response(import_paperwork.packing_list_pdf(info), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="PL_{name}.pdf"'})


@router.get("/{po_id}/bill-match", summary="The PO's lines next to the supplier bills checked against it, with the differences (quantity, unit price, freight) as figures")
def bill_match(po_id: int, user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.core.money_view import hide_po
    from app.services import bill_match as bm

    try:
        po = hide_po(purchase_orders.get(po_id), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)
    return bm.for_po(po_id, po)


@router.post("/{po_id}/email-draft", summary="Queue the vendor email (PO PDF + design files) for a person to OK; nothing is sent here")
def email_draft(po_id: int, body: Dict[str, Any] = Body(default={}), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        ids = body.get("file_ids") if isinstance(body, dict) else None
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, int) for i in ids)):
            raise jobs.JobError("file_ids must be a list of file numbers.")
        return _hide(purchase_orders.email_draft(po_id, user, ids), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.get("/{po_id}/prefill", summary="What is remembered so nothing is retyped: the vendor's email (this PO's, the last one used for this vendor, or the vendor list's) and, for managers, the last price and quantity for each line's item")
def prefill(po_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return purchase_orders.prefill(po_id, user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.post("/{po_id}/send", summary="ONE action to send the purchase order ({approve_and_send:true, override_reason?} is a manager's single call: approve with the same gates, then send, answering with the outcome and the facts): without confirm it queues and shows the vendor email; with {confirm:true, action_id} it sends that draft (outbound guard runs again), marks the PO sent and returns the job's fresh next_steps. Versioned: {version} is the job version")
def send_po(po_id: int, body: Dict[str, Any] = Body(default={}), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import job_actions

    try:
        if body.get("version"):
            job_actions.check(purchase_orders.get(po_id)["job_id"], body["version"])
        reason = body.get("override_reason")
        if reason is not None and not isinstance(reason, str):
            raise HTTPException(status_code=400, detail="The reason must be written text.")
        reason = (reason or "")[:300]
        out = purchase_orders.send_flow(po_id, user, bool(body.get("confirm")), body.get("action_id"), body.get("file_ids"), bool(body.get("approve_and_send")), reason, body.get("to"))
        return _hide(out, user) if isinstance(out, dict) and "vendor_email" in out else out
    except job_actions.JobStale as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.post("/{po_id}/mark-sent", summary="\"I already sent this purchase order myself\" ({how: email|phone|portal|other, when?, note?, version?}): records who, how and when, moves an approved PO to Sent and makes the deposit due. Sends nothing. A manager, or the person who made the PO")
def mark_sent(po_id: int, body: Dict[str, Any] = Body(...), version: Optional[str] = Query(None, max_length=40), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from app.services import job_actions

    try:
        sent = version or body.get("version")
        if sent:
            job_actions.check(purchase_orders.get(po_id)["job_id"], sent)
        return _hide(purchase_orders.mark_sent_by_hand(po_id, body.get("how"), body.get("when"), body.get("note"), user), user)
    except job_actions.JobStale as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.post("/{po_id}/resolve-send", summary="A manager settles a PO whose send was interrupted: it did go ({sent: true}) or it did not")
def resolve_send(po_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        return _hide(purchase_orders.resolve_send(po_id, bool(body.get("sent")), user), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.post("/{po_id}/cancel", summary="A manager cancels a purchase order, with a reason. Nothing is emailed; if the vendor already has it, the answer says to tell them")
def cancel(po_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_manager)) -> Dict[str, Any]:
    try:
        if not isinstance(body.get("reason"), str):
            raise jobs.JobError("Give the reason as text.")
        return _hide(purchase_orders.cancel(po_id, body["reason"], user), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.post("/{po_id}/revision-ack", summary="Record which drawing revision the vendor acknowledged for one line: {line, revision, by}")
def revision_ack(po_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return _hide(purchase_orders.record_revision_ack(po_id, body.get("line"), body.get("revision"), body.get("by"), user), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)


@router.patch("/{po_id}/customs", summary="Customs details by line ({lines: [{line, hts_code, origin, uom, net_kg, cert_required}], incoterm, incoterm_place}) on an approved or sent PO; lines are not resent")
def customs(po_id: int, body: Dict[str, Any] = Body(...), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return _hide(purchase_orders.set_customs(po_id, body, user), user)
    except (LookupError, jobs.JobError, ValueError, TypeError) as exc:
        _fail(exc)


@router.post("/{po_id}/acknowledge", summary="Mark a sent purchase order as acknowledged by the vendor")
def acknowledge(po_id: int, user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        return _hide(purchase_orders.acknowledge(po_id, user), user)
    except (LookupError, jobs.JobError, ValueError) as exc:
        _fail(exc)
