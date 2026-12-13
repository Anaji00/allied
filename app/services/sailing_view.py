"""Sailing visibility for the "Being made" step: when the goods are ready, which weekly sailing they make, whether that makes the customer's date, and how far behind a missed sailing puts them.
Built from the vendor watchdog's own assessment (coordination/vendors.py) and the sailing rule (coordination/sailing.py), so the screen and the watchdog always agree. Reading only; no money in it,
so operators and viewers get it too."""
import math
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from app.core.database import SessionLocal
from app.core.logging import logger
from app.models.db_models import VendorJobDB


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _nice(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def of_assessed(j: Dict[str, Any]) -> Dict[str, Any]:
    """The sailing facts of one vendor order that has been through vendors.assess():
    {ready_date, expected_sailing, makes_customer_date, weeks_behind_if_missed, if_missed_sails_on, state, waiting_for_deposit, deposit_paid, sentence}.
    expected_sailing, if_missed_sails_on and weeks_behind_if_missed are null when the weekly sailing does not apply (US vendor, not by sea, rule off) or when there is no ready date yet."""
    from app.services.coordination import sailing

    ready, need = _day(j.get("expected")), _day(j.get("need_by"))
    shipped = bool(j.get("shipped_on"))
    sail = sailing.next_sailing(ready) if ready and not shipped and sailing.applies(j) else None
    ship = sail or ready
    makes = None if (shipped or not (ship and need)) else ship <= need
    later = sail + timedelta(days=7) if sail else None
    weeks = None
    if later:
        weeks = max(1, math.ceil(((later - need).days if need else 7) / 7))
    if sail and ready:
        words = f"Ready {_nice(ready)}, sails {_nice(sail)}." + (f" Miss it and it sails {_nice(later)}." if later else "")
    elif ready and not shipped:
        words = f"Ready {_nice(ready)}."
    else:
        words = ""
    if j.get("waiting_for_deposit"):
        words = ("Waiting for the deposit: the vendor starts once it is paid. " + words).strip()
    return {"ready_date": ready.isoformat() if ready else None, "expected_sailing": sail.isoformat() if sail else None, "makes_customer_date": makes,
            "weeks_behind_if_missed": weeks, "if_missed_sails_on": later.isoformat() if later else None, "state": j.get("state"),
            "waiting_for_deposit": bool(j.get("waiting_for_deposit")), "deposit_paid": j.get("deposit_paid"), "sentence": words}


def decorate_vendor_jobs(rows: Any) -> None:
    """Adds the sailing facts to each assessed vendor order of the vendor board, in place, under `sailing`."""
    for j in rows or []:
        if isinstance(j, dict) and "state" in j:
            try:
                j["sailing"] = of_assessed(j)
            except Exception as exc:  # noqa: BLE001 - one odd line never stops the board
                logger.warning(f"Sailing view: one vendor line skipped: {type(exc).__name__}")


def for_job(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One entry per purchase order of the job that has a vendor line: {po_number, vendor, ...of_assessed}. Empty when none yet."""
    from app.services.coordination import notify as alerts, vendors

    out: List[Dict[str, Any]] = []
    on = alerts.today()
    with SessionLocal() as db:
        for p in job.get("purchase_orders") or []:
            if not isinstance(p, dict):
                continue
            if p.get("id") and p.get("status") not in ("SENT", "ACKNOWLEDGED"):
                continue                       # a draft or approved-but-unsent order is not being made yet: it shows under waiting, not here
            row = None
            if p.get("id"):
                row = db.query(VendorJobDB).filter(VendorJobDB.purchase_order_id == p["id"]).first()
            if row is None and p.get("po_number"):
                row = db.query(VendorJobDB).filter(VendorJobDB.po_number == str(p["po_number"])).first()
            if row is None:
                continue
            j = vendors._as_dict(row)
            try:
                j.update(vendors.assess(j, None, None, on))
                out.append({"po_number": p.get("po_number"), "vendor": p.get("vendor") or j.get("vendor"), **of_assessed(j)})
            except (OverflowError, ValueError):
                continue
    return out
