"""One clock for "today". The app stores times in UTC but people think in the business time zone (BUSINESS_TZ, America/Chicago). Using the machine's own date (`date.today()`) against a UTC timestamp
is wrong for part of every day: after 18:00 Chicago time the UTC date is already tomorrow, so an age comes out as -1 day. Everything that needs "today", or the day a timestamp fell on, uses these."""
import logging
from datetime import date, datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import settings

DEFAULT_TZ = "America/Chicago"
_warned = set()


def business_tz() -> ZoneInfo:
    """The business time zone from BUSINESS_TZ. A wrong or empty value (a typo in .env) falls back to America/Chicago and is logged once, so one bad setting never breaks every screen that asks for "today"."""
    name = str(settings.BUSINESS_TZ or "").strip()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError, KeyError):
        if name not in _warned:
            _warned.add(name)
            logging.getLogger("allied_bridge").warning("BUSINESS_TZ %r is not a time zone; using %s until it is fixed", name, DEFAULT_TZ)
        return ZoneInfo(DEFAULT_TZ)


def business_now() -> datetime:
    return datetime.now(business_tz())


def business_today() -> date:
    return business_now().date()


def business_date_of(at: Optional[datetime]) -> Optional[date]:
    """The business-time-zone calendar day a timestamp fell on. A timestamp with no zone is read as UTC (that is how the database stores them)."""
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(business_tz()).date()
