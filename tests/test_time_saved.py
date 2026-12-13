"""time_saved: about how much typing the app saved, for managers only, an estimate from a setting, no money. Temp DB."""
import json

from app.config import settings
from app.services import time_saved
from tests.test_job_checklist import _job_with_draft_po  # noqa: F401
from tests.test_money_owed import H


def _cl(states):
    keys = ["quote_sheet", "customer_quote", "packing_list", "sales_order", "purchase_order", "order_info_sheet", "track_in_monday"]
    return [{"key": k, "state": s} for k, s in zip(keys, states)]


def test_by_default_there_are_no_minutes_only_the_steps_prepared(monkeypatch):
    t = time_saved.for_checklist([{"key": "quote_sheet", "label": "Quote sheet", "state": "done"}, {"key": "customer_quote", "label": "Customer quote", "state": "done"}] + [{"key": f"k{i}", "state": "locked"} for i in range(7)])
    assert "minutes_saved" not in t and "minute" not in t["text"].lower() and t["text"] == "Prepared for you: quote sheet, customer quote (2 of 9 steps)"


def test_minutes_come_from_the_setting_and_the_words_say_about(monkeypatch):
    monkeypatch.setattr(settings, "TIME_SAVED_SHOW_MINUTES", True)
    monkeypatch.setattr(settings, "TIME_SAVED_MINUTES", json.dumps({"quote_sheet": 20, "customer_quote": 15, "purchase_order": 25}))
    t = time_saved.for_checklist(_cl(["done", "done", "locked", "locked", "done", "locked", "locked"]))
    assert t["steps_prepared"] == 3 and t["steps_by_hand"] == 4 and t["minutes_saved"] == 60 and t["text"].startswith("3 of 7 steps prepared") and "about 1 hour" in t["text"]
    assert "$" not in json.dumps(t) and "estimate" in t["basis"].lower()
    monkeypatch.setattr(settings, "TIME_SAVED_MINUTES", "not json")
    assert time_saved.for_checklist(_cl(["done"] * 7))["minutes_saved"] == 0


def test_only_managers_see_time_saved_on_the_job_and_on_today(client, auth_enforced, monkeypatch):
    j, _po = _job_with_draft_po()
    ref = j["ref"]
    m = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    assert m["time_saved"]["steps_total"] == 9 and "checklist" in m
    o = client.get(f"/api/v1/jobs/{ref}", headers=H("OPERATOR")).json()
    assert "time_saved" not in o and o["checklist"]
    v = client.get(f"/api/v1/jobs/{ref}", headers=H("VIEWER")).json()
    assert not v.get("checklist") and "time_saved" not in v
    page_m = client.get(f"/api/v1/jobs/{ref}/page", headers=H("MANAGER")).json()["job"]
    page_o = client.get(f"/api/v1/jobs/{ref}/page", headers=H("OPERATOR")).json()["job"]
    assert page_m["time_saved"] and page_m["checklist"] and not page_o.get("time_saved") and page_o["checklist"]
    page_v = client.get(f"/api/v1/jobs/{ref}/page", headers=H("VIEWER")).json()["job"]
    assert "checklist" not in page_v or page_v["checklist"] is None
    monkeypatch.setattr(settings, "TIME_SAVED_WAIT_SECONDS", 60.0)                          # a cold build may take a moment on a slow machine; the figure is simply left out until it is ready
    day_m = client.get("/api/v1/my-day", headers=H("MANAGER")).json()
    assert day_m["time_saved"]["jobs"] >= 1 and (day_m["time_saved"]["text"] is None or "steps prepared" in day_m["time_saved"]["text"])
    assert "time_saved" not in client.get("/api/v1/my-day", headers=H("OPERATOR")).json()


def test_nothing_prepared_means_no_text_at_all():
    t = time_saved.for_checklist([{"key": f"k{i}", "state": "locked"} for i in range(9)])
    assert t["steps_prepared"] == 0 and t["text"] is None
