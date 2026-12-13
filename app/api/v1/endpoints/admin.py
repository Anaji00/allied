"""Administrator pages: account safety, health, and the restore guide. Administrators only (the guide and health also for managers). Nothing here restores, sends or writes to monday or Sage."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.core.security import require_admin, require_manager, require_viewer
from app.services import account_safety, admin_health

router = APIRouter()


@router.get("/security", summary="Account-safety settings: the idle timeout and the temporary-password rules")
def security(_admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    return account_safety.policy()


class IdleBody(BaseModel):
    idle_minutes: int = Field(..., ge=0, le=1440, description="0 turns it off; otherwise 5 to 1440 minutes")


@router.put("/security/idle-timeout", summary="Set how long a manager or administrator may be idle before being signed out (saved; applies at once)")
def set_idle(body: IdleBody, admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    try:
        return account_safety.set_idle(body.idle_minutes, admin)
    except account_safety.SafetyError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/accounts/{email}/reset-password", summary="Reset someone's password to a one-time temporary one: shown once here, never emailed, expires, and they must choose their own at first sign-in. Ends their open sessions")
def reset_password(email: str, response: Response, admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return account_safety.reset_password(email, admin)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sessions", summary="Who is signed in right now (no tokens shown)")
def sessions(_admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    return account_safety.sessions()


class SignOutBody(BaseModel):
    include_me: bool = False


@router.post("/sessions/sign-everyone-out", summary="End every session now; everyone signs in again (you stay in unless include_me)")
def sign_out(body: SignOutBody, admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    return account_safety.sign_everyone_out(admin, body.include_me)


@router.get("/two-factor-design", summary="The plan for two-step sign-in (design only: nothing is switched on)")
def two_factor(_admin: dict = Depends(require_admin)) -> Dict[str, Any]:
    return account_safety.TWO_FACTOR_DESIGN


@router.get("/health", summary="Backups, monday, disk, queues, failed sends and production flags, each green, amber or red with a one-line fix")
def health(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return admin_health.health()


@router.get("/restore-guide", summary="The last backup and the exact restore steps as text. Steps only: the app never restores from the screen")
def restore_guide(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    return admin_health.restore_guide()


# ---- money-aware helpers for managers: price memory and the vendor scorecard

from fastapi import Query  # noqa: E402

money_router = APIRouter()


@money_router.get("/price-memory", summary="Last price paid per part per vendor (managers and administrators only), with the range and how many times it was bought")
def price_memory_list(vendor: str = Query("", max_length=200), part: str = Query("", max_length=200), history: bool = False, limit: int = Query(100, ge=1, le=500),
                      _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import price_memory

    rows = price_memory.history(vendor, part, limit) if history else price_memory.last_prices(vendor, part)[:limit]
    return {"count": len(rows), "history": history, "items": rows}


@money_router.get("/price-memory/po/{po_id}", summary="Check one purchase order's lines against the last price from the same vendor; lines more than threshold percent above are flagged")
def price_memory_po(po_id: int, threshold: float = Query(10.0, ge=0, le=500), _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import price_memory

    try:
        return price_memory.for_po(po_id, threshold)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@money_router.get("/vendor-scorecard", summary="Per vendor: on-time rate, average days late, times the date moved, response time (managers and administrators only)")
def vendor_scorecard(min_orders: int = Query(1, ge=1, le=100), _user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import vendor_scorecard as sc

    return sc.build(min_orders)


notifications_router = APIRouter()


class NotifRead(BaseModel):
    keys: list = Field(..., min_length=1, max_length=200)


@notifications_router.get("", summary="My in-app notifications: hand-offs, approvals waiting, replies that arrived, followed jobs that changed. De-duplicated, role-filtered, with the unread count (nothing is emailed or pushed)")
def my_notifications(unread_only: bool = False, limit: int = Query(100, ge=1, le=300), user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services import app_notifications

    return app_notifications.listing(user, unread_only, limit)


@notifications_router.post("/read", summary="Mark some notifications read (by key)")
def notifications_read(body: NotifRead, user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services import app_notifications

    try:
        return app_notifications.mark_read(user, [str(k) for k in body.keys])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@notifications_router.post("/read-all", summary="Mark all my notifications read")
def notifications_read_all(user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    from app.services import app_notifications

    return app_notifications.read_all(user)
