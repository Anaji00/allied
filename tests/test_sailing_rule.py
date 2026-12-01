"""The Thursday rule: an overseas vendor's sea shipment leaves only on the weekly sailing day; missing it costs a week, and the watchdog says so. Pure functions and the watchdog's assessment; no database."""
from datetime import date

import pytest

from app.config import settings
from app.services.coordination import sailing, vendors

ZIBO = "Zibo Supereal Industrial Ceramic Co. Ltd"      # China, in the vendor master
NIBROCK = "Nibrock, Inc."                              # USA


def _job(vendor=ZIBO, mode="SEA", promised="2026-11-27", need="2026-12-01"):
    return {"vendor": vendor, "mode": mode, "promised_on": promised, "ordered_on": "2026-10-01", "need_by": need, "source": "manual", "acknowledged_on": "2026-10-02"}


def test_the_next_sailing_is_the_first_thursday_on_or_after_the_ready_date():
    assert sailing.day_name() == "Thursday"
    assert sailing.next_sailing(date(2026, 11, 26)) == date(2026, 11, 26)                 # ready on a Thursday: it sails that day
    assert sailing.next_sailing(date(2026, 11, 25)) == date(2026, 11, 26)                 # Wednesday: the next day
    assert sailing.next_sailing(date(2026, 11, 27)) == date(2026, 12, 3)                  # Friday: missed it, a week later
    assert sailing.next_sailing(date(2026, 11, 23)) == date(2026, 11, 26)


def test_it_binds_only_sea_shipments_from_overseas_vendors_and_can_be_switched_off(monkeypatch):
    assert sailing.applies(_job()) and not sailing.applies(_job(mode="AIR")) and not sailing.applies(_job(vendor=NIBROCK)) and not sailing.applies(_job(vendor="Somebody New"))
    assert sailing.sails_on(_job(), date(2026, 11, 27)) == date(2026, 12, 3) and sailing.sails_on(_job(), date(2026, 11, 26)) is None and sailing.sails_on(_job(), None) is None
    monkeypatch.setattr(settings, "SAILING_WEEKDAY", -1)
    assert not sailing.applies(_job()) and sailing.next_sailing(date(2026, 11, 27)) == date(2026, 11, 27)


def test_a_cutoff_lead_moves_the_sailing_later(monkeypatch):
    monkeypatch.setattr(settings, "SAILING_CUTOFF_DAYS", 2)
    assert sailing.next_sailing(date(2026, 11, 25)) == date(2026, 12, 3)                  # Wednesday plus 2 days is Friday: the next Thursday


def test_ready_on_a_friday_with_a_tuesday_deadline_is_flagged_as_will_miss_because_it_sails_a_week_later():
    out = vendors._assess_core(_job(promised="2026-11-27", need="2026-12-01"), None, None, date(2026, 11, 23))
    assert out["state"] == "will_miss" and out["sails_on"] == "2026-12-03" and out["slack_days"] == -2
    assert any("only sails on Thursdays" in r and "Dec 3" in r for r in out["reasons"])


def test_ready_before_the_thursday_makes_the_date_and_a_us_vendor_is_not_held_to_it():
    ok = vendors._assess_core(_job(promised="2026-11-25", need="2026-12-10"), None, None, date(2026, 11, 23))
    assert ok["state"] != "will_miss" and ok["sails_on"] == "2026-11-26"
    us = vendors._assess_core(_job(vendor=NIBROCK, promised="2026-11-27", need="2026-12-01"), None, None, date(2026, 11, 23))
    assert us["sails_on"] is None and us["state"] != "will_miss" and us["slack_days"] == 4
    air = vendors._assess_core(_job(mode="AIR", promised="2026-11-27", need="2026-12-01"), None, None, date(2026, 11, 23))
    assert air["sails_on"] is None and air["state"] != "will_miss"
