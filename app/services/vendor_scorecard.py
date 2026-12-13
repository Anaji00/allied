"""Vendor scorecard for managers and administrators: on-time rate, average days late, how often the promised date moved, and how fast they answer. Built from the vendor orders the board already holds.
Reading only. The on-time and days-late figures come from the same scorecard the vendor board uses, so the two never disagree."""
import statistics
from datetime import date
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import VendorJobDB
from app.services.coordination import vendors


def _d(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _grade(otd: Optional[float], moved_rate: float) -> str:
    if otd is None:
        return "not_enough_data"
    if otd >= settings.VENDOR_OTD_TARGET and moved_rate <= 0.25:
        return "good"
    return "watch" if otd >= settings.VENDOR_OTD_TARGET * 0.8 else "poor"


def build(min_orders: int = 1) -> Dict[str, Any]:
    base = vendors.scorecard()
    ack: Dict[str, List[int]] = {}
    orders: Dict[str, int] = {}
    moved: Dict[str, int] = {}
    with SessionLocal() as db:
        for j in db.query(VendorJobDB):
            orders[j.vendor] = orders.get(j.vendor, 0) + 1
            if (j.slips or 0) > 0 or (j.promised_original and j.promised_on and j.promised_original != j.promised_on):
                moved[j.vendor] = moved.get(j.vendor, 0) + 1
            a, o = _d(j.acknowledged_on), _d(j.ordered_on)
            if a and o and a >= o:
                ack.setdefault(j.vendor, []).append((a - o).days)
    rows = []
    for name, c in base.items():
        n = orders.get(name, 0)
        if n < min_orders:
            continue
        resp = ack.get(name, [])
        moved_n = moved.get(name, 0)
        rate = moved_n / n if n else 0.0
        otd = c.get("otd_promise")
        text = (f"{name}: " + (f"{round(otd * 100)}% on time" if otd is not None else "no finished orders to judge yet") + (f", {c['avg_days_late']:g} days late on average when late" if c.get("avg_days_late") else "")
                + f", date moved on {moved_n} of {n} orders" + (f", answers in {statistics.median(resp):g} day(s)" if resp else ", answer time not recorded") + ".")
        rows.append({"vendor": name, "orders": n, "open": c["open"], "finished": c["shipped"], "on_time_rate": otd, "avg_days_late": c.get("avg_days_late") or 0, "times_date_moved": c["slips"], "orders_with_moved_date": moved_n,
                     "avg_response_days": round(statistics.mean(resp), 1) if resp else None, "median_response_days": statistics.median(resp) if resp else None, "answered_orders": len(resp),
                     "grade": _grade(otd, rate), "text": text, "link": "/vendors"})
    rows.sort(key=lambda r: (r["on_time_rate"] is None, r["on_time_rate"] if r["on_time_rate"] is not None else 2))
    return {"target": settings.VENDOR_OTD_TARGET, "count": len(rows), "items": rows}
