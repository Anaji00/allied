"""ONE rule for "waiting a long time" and for Chase: promised date passed, else the wait threshold; the row says which (basis). Temp DB."""
import uuid
from datetime import date, timedelta

from app.services.coordination import vendors
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _order(api, promised, asked_days_ago=40):
    return vendors.create({"vendor": f"Granite Works {uuid.uuid4().hex[:4]}", "description": "Plate", "po_number": str(uuid.uuid4().int % 90000 + 10000), "owner_email": api.email("MANAGER"),
                           "ordered_on": (date.today() - timedelta(days=asked_days_ago)).isoformat(), "promised_on": promised.isoformat()}, {"email": api.email("MANAGER")})


def test_a_vendor_promised_later_is_waiting_but_not_long_and_not_on_the_chase_list(api):
    from app.services import my_day, today_cache

    future = _order(api, date.today() + timedelta(days=18))
    past = _order(api, date.today() - timedelta(days=6))
    today_cache.mark_dirty()
    mgr = {"email": api.email("MANAGER"), "role": "MANAGER"}
    ch = {r.get("po_number"): r for r in my_day.chase(mgr)["items"]}
    assert future["po_number"] not in ch                                                    # promised Dec 30-style: not due, nobody to chase
    assert past["po_number"] in ch and "promised" in ch[past["po_number"]]["basis"]
    ev = my_day.waiting_everyone()
    items = {i["item_ref"]: i for i in ev["items"]}
    assert items[str(future["id"])]["waiting_long"] is False and "not due yet" in items[str(future["id"])]["basis"]
    assert items[str(past["id"])]["waiting_long"] is True
    t = my_day.totals(mgr)
    assert t["waiting_long"] <= t["waiting_others"] and t["chase_people"] <= t["chase"]


def test_money_says_none_recorded_not_none_owed(api):
    from app.services import money_owed

    got = money_owed.summary()["we_owe_vendors"]
    assert got["state"] in ("owed", "none_recorded") and got["say"]
    if got["state"] == "none_recorded":
        assert "none is recorded here" in got["say"] and "owe vendors nothing" not in got["say"].lower()
