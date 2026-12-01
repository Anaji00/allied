"""The time-of-day bug: the machine's own date compared with a UTC timestamp is wrong after 18:00 Chicago time (the UTC date is already tomorrow). The clock is fixed at 21:57 Chicago on 30 Nov 2026
(= 03:57 UTC on 1 Dec) and every fixed spot must still behave. Temporary database; nothing real."""
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.core import clock
from app.core.database import SessionLocal
from app.models.db_models import OrderDB
from tests.test_adversary_round42 import _delivered_order, _job, api  # noqa: F401  (the same api fixture and helpers)

EVENING = datetime(2026, 11, 30, 21, 57, tzinfo=ZoneInfo("America/Chicago"))


@pytest.fixture()
def evening(monkeypatch):
    monkeypatch.setattr(clock, "business_now", lambda: EVENING)
    return EVENING


def test_the_clock_helpers_use_the_business_day_not_the_utc_day(evening):
    assert clock.business_today() == date(2026, 11, 30)
    assert clock.business_date_of(datetime(2026, 12, 1, 3, 57)) == date(2026, 11, 30)            # a stored (zone-less, UTC) timestamp from this evening
    assert clock.business_date_of(datetime(2026, 12, 1, 3, 57, tzinfo=timezone.utc)) == date(2026, 11, 30)
    assert clock.business_date_of(None) is None


def test_an_order_delivered_this_evening_is_in_the_unbilled_queue_with_age_zero(api, evening):
    so = f"7{uuid.uuid4().int % 10**5:05d}"
    _job(so=so)
    _delivered_order(so, f"PO-{so}")
    with SessionLocal() as db:
        db.query(OrderDB).filter(OrderDB.sales_order_number == so).update({"created_at": datetime(2026, 12, 1, 3, 57)})      # 03:57 UTC = this evening in Chicago
        db.commit()
    out = api("get", "/billing/unbilled", role="OPERATOR").json()
    mine = next(i for i in out["items"] if i["sales_order_number"] == so)
    assert mine["waiting_days"] == 0
    assert not any(i["sales_order_number"] == so for i in api("get", "/billing/unbilled", role="OPERATOR", params={"min_days": 1}).json()["items"])


def test_other_places_that_ask_for_today_agree_at_this_hour(evening):
    from app.services import carrier_rates, pipelines

    assert carrier_rates.age_days({"as_of": "2026-11-30"}) == 0                                   # checked today, in Chicago, is 0 days old, not -1
    assert carrier_rates.age_days({"as_of": "2026-11-29"}) == 1
    assert pipelines.read_date("11/30/2026")["iso"] == "2026-11-30"                               # a date typed today is inside the window, not "in the future"
