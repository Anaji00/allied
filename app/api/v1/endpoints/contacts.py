"""Contacts: customers, vendors and carriers with their last order and open orders. Edit a customer or vendor with PATCH /records/{customer|vendor}/{ref}."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.security import require_operator
from app.services import contacts

router = APIRouter()


@router.get("", summary="Customers, vendors or carriers: name, email, phone, last order, open orders, owner")
def listing(kind: str = Query("customer", max_length=10), q: str = Query("", max_length=100), limit: int = Query(200, ge=1, le=1000), sort: str = Query("name", max_length=16),
            include_requests: bool = Query(False, description="customers only: also list customers that exist only on quote requests or jobs (read-only rows, source quote_request or job)"),
            _user: dict = Depends(require_operator)) -> Dict[str, Any]:
    try:
        from app.services import row_rules

        out = contacts.listing(kind, q, limit, sort, _user)
        if include_requests and kind == "customer":
            from app.services import customer_suggest

            full = customer_suggest.request_only(q, 1000)
            base = list(out["items"])
            out["items"] = base + full[:max(0, limit - len(base))]                    # never more rows than `limit`
            out["request_only"] = len(full)                                           # how many request-only customers match (a part of `total`)
            out["total"] = int(out.get("total") or 0) + len(full)
            out["count"] = len(out["items"])                                          # count is always the number of rows in `items`; total is how many match in all
        from app.services import accounts

        for r in out.get("items") or []:
            r.setdefault("id", accounts.account_id(kind, r["ref"]) if r.get("ref") is not None else None)       # the company page id, the same as /accounts
        row_rules.decorate("record", out.get("items"), _user)
        return out
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
