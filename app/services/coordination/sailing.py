"""The Thursday rule: a non-US vendor's sea shipment leaves only on the weekly sailing day (Thursday), and missing it means a week later.

The vendor says when the goods are READY; the earliest they sail is the next sailing day on or after that date (plus SAILING_CUTOFF_DAYS of lead, 0 by default). The vendor watchdog uses that sailing date, not the
ready date, when it asks "will this make the customer's date?". A US vendor or an air shipment is not bound to the weekly sailing. Setting SAILING_WEEKDAY to -1 turns the rule off. Nothing here sends anything."""
from datetime import date, timedelta
from typing import Any, Dict, Optional

from app.config import settings

_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def weekday() -> int:
    try:
        d = int(settings.SAILING_WEEKDAY)
    except (TypeError, ValueError):
        return -1
    return d if 0 <= d <= 6 else -1


def day_name() -> str:
    d = weekday()
    return _NAMES[d] if d >= 0 else ""


def applies(job: Dict[str, Any]) -> bool:
    """True for a sea shipment from a vendor outside the US (read from the vendor master's address). Unknown vendors are not assumed to be bound."""
    if weekday() < 0 or str(job.get("mode") or "").upper() != "SEA":
        return False
    from app.services.quote_sheet import vendor_origin

    return vendor_origin(job.get("vendor")) == "NON_US"


def next_sailing(ready: date) -> date:
    """The first sailing day on or after the ready date plus the cutoff lead."""
    w = weekday()
    if w < 0:
        return ready
    earliest = ready + timedelta(days=max(0, int(settings.SAILING_CUTOFF_DAYS)))
    return earliest + timedelta(days=(w - earliest.weekday()) % 7)


def sails_on(job: Dict[str, Any], ready: Optional[date]) -> Optional[date]:
    """The sailing date when the rule applies and it is later than the ready date; otherwise None."""
    if ready is None or not applies(job):
        return None
    s = next_sailing(ready)
    return s if s > ready else None
