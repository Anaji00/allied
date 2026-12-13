"""Wave 2 pages: the leader's numbers and trust page, what changed, a caller's order status, repeat orders and past prices, the data-quality sweep, and the secretary's day. All read only."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Query

from app.core.security import require_manager, require_operator
from app.services import leader_pages

router = APIRouter()


@router.get("/leader/numbers", summary="How are we doing: six plain numbers with a colour each (managers)")
def numbers(user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return leader_pages.numbers(user)


@router.get("/leader/trust", summary="Can we trust what we see: last backup, mail read, monday read, Sage file, sign-in trouble, each green, amber, red or grey (managers)")
def trust(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return leader_pages.trust()


@router.get("/changes", summary="What changed since I last looked (default: the last 24 hours), in plain words, newest first; no amounts")
def changes(since: Optional[str] = Query(None, max_length=40, description="An ISO time; keep the `now` from the last answer and send it back next time"), limit: int = Query(100, ge=1, le=300),
            user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return leader_pages.changes(user, since, limit)


@router.get("/status/customer", summary="Where is this customer's order: search by their PO number, our sales order number or their name; a plain sentence per order, no prices")
def customer_status(q: str = Query(..., min_length=1, max_length=80), limit: int = Query(10, ge=1, le=25), _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return leader_pages.status_lookup(q, limit)


@router.post("/status/customer/{sales_order}/tell-customer", summary="Draft a note to the customer with where their order stands (the same headline as the lookup). A DRAFT: customer-blind, nothing is sent")
def tell_customer(sales_order: str, body: Optional[Dict[str, Any]] = Body(None), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    from fastapi import HTTPException

    b = body or {}
    try:
        return leader_pages.tell_customer(sales_order, user, b.get("email"), b.get("confirm") is True, b.get("name"))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/lookup/repeat-orders", summary="Earlier orders for a customer and/or an item; managers also get what vendors charged before")
def repeat_orders(customer: str = Query("", max_length=80), item: str = Query("", max_length=80), limit: int = Query(15, ge=1, le=50), user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return leader_pages.repeat_finder(user, customer, item, limit)


@router.get("/quality/sweep", summary="Rows that look duplicated or forgotten, and how many reviews each engineer holds (managers); nothing is changed")
def quality(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return leader_pages.quality_sweep()


@router.get("/secretary/day", summary="The secretary's day on one page: mail, who owes us, after delivery, quiet quotes, drafts waiting")
def secretary_day(user: dict = Depends(require_operator)) -> Dict[str, Any]:
    return leader_pages.secretary_day(user)
