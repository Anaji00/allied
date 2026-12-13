"""How late something is, worked out ONCE. Every list and sentence that says "N days late" for a vendor order takes the number from here (calendar days past the date it was due, on the business-timezone
calendar), so Today, the vendor board, the alerts and the chase list can never show two different numbers for the same late purchase order. The other number, "days waiting" (working days since the ball
moved), is a different fact and is always labelled as waiting, never as late."""
from datetime import date
from typing import Any, Dict, Optional


def today() -> date:
    from app.core.clock import business_today

    return business_today()


def days_late(due: Optional[date], on: Optional[date] = None) -> int:
    """Calendar days past `due` on the business calendar; 0 when it is not past due (or there is no date)."""
    if due is None:
        return 0
    return max(0, ((on or today()) - due).days)


def phrase(n: int) -> str:
    return f"{n} day{'s' if n != 1 else ''} late"


def for_vendor_jobs() -> Dict[int, Dict[str, Any]]:
    """vendor order id -> {days_late, text, promised_on, state} for every vendor order the watchdog calls late (the same assessment the vendor board shows)."""
    from app.services.coordination import vendors

    out: Dict[int, Dict[str, Any]] = {}
    for j in vendors.overview().get("jobs") or []:
        n = j.get("days_late")
        if j.get("id") is not None and n:
            out[int(j["id"])] = {"days_late": int(n), "text": phrase(int(n)), "promised_on": j.get("promised_on"), "state": j.get("state")}
    return out
