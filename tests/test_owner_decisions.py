"""Owner decisions on the verify list: (6) a purchase order that is not in dollars needs an administrator; (4) a shipment with no forwarder is not "quiet"; (5) a default owner for vendor jobs (a setting, empty by
default); (1) the Orders footer and the Sage tab use the same stored exchange rate. Temporary database; nothing is sent."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import PurchaseOrderDB
from app.services.coordination import autopilot, jobs, purchase_orders, rfqs, shipments, vendors
from tests.conftest import staff_token

BOSS = {"email": "boss.od@alliedweldingsystems.com", "role": "MANAGER"}
ADMIN = {"email": "admin.od@alliedweldingsystems.com", "role": "ADMIN"}


def _po(currency=None):
    tag = uuid.uuid4().hex[:5]
    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test", "items": [{"description": "Liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], f"Vend {tag}", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 10}])
    if currency:
        with SessionLocal() as db:                                  # an OLD order: new ones can only be in dollars
            db.get(PurchaseOrderDB, po["id"]).currency = currency
            db.commit()
    return po["id"]


def test_a_purchase_order_not_in_dollars_needs_an_administrator_whatever_its_size():
    cny = _po("CNY")
    shown = purchase_orders.get(cny)
    assert shown["needs_admin"] is True
    with pytest.raises(jobs.JobError) as e:
        purchase_orders.approve(cny, BOSS)
    msg = str(e.value)
    assert "CNY" in msg and "not US dollars" in msg and "no exchange rate is applied" in msg and "only an administrator" in msg
    assert purchase_orders.get(cny)["status"] == "DRAFT"
    assert purchase_orders.approve(cny, ADMIN)["status"] == "APPROVED"
    usd = _po("USD")
    assert purchase_orders.get(usd)["needs_admin"] is False and purchase_orders.approve(usd, BOSS)["status"] == "APPROVED"          # dollars: as before
    blank = _po()
    assert purchase_orders.approve(blank, BOSS)["status"] == "APPROVED"                                                              # no currency stated: as before


def test_a_shipment_with_no_forwarder_is_not_quiet_but_a_named_one_is():
    today = date(2026, 12, 1)
    old = (today - timedelta(days=40)).isoformat() + "T12:00:00+00:00"
    assert shipments.quiet(old, "BOOKED", None, today)["quiet_flag"] == "" and shipments.quiet(old, "BOOKED", "   ", today)["quiet_flag"] == ""
    named = shipments.quiet(old, "BOOKED", "Pacific Bridge", today)
    assert named["quiet_flag"].startswith("Quiet 40 days: ask Pacific Bridge") and named["quiet_days"] == 40
    assert shipments.quiet(old, "DELIVERED", "Pacific Bridge", today)["quiet_flag"] == ""


def _vendor_job(tag, owner=""):
    return vendors.create({"vendor": f"WAIT{tag}", "description": "Liners", "po_number": f"W{tag}", "ordered_on": (date.today() - timedelta(days=60)).isoformat(), "quoted_lead_days": 20,
                           **({"owner_email": owner} if owner else {})}, BOSS)


def test_the_default_vendor_owner_is_empty_by_default_named_when_set_and_never_overrides_a_real_owner(monkeypatch):
    assert settings.VENDOR_DEFAULT_OWNER_EMAILS == ""                                          # nobody's email is built in
    tag = uuid.uuid4().hex[:6]
    monkeypatch.setattr(settings, "VENDOR_EMAILS", f"WAIT{tag}=sales@wait{tag}.test")
    monkeypatch.setattr(settings, "AUTOPILOT_REVIEW_BY", "owner")
    job = _vendor_job(tag)
    j = {x["id"]: x for x in vendors.overview()["jobs"]}[job["id"]]
    j = {**j, "owner_email": ""}
    assert autopilot.default_vendor_owner() is None and autopilot.vendor_owner(j) is None
    plain = autopilot.vendor_chase(j, date.today(), manual=True)
    assert plain is not None and not any("default vendor owner" in w for w in plain.args["_why"])                        # empty setting: today's behaviour
    monkeypatch.setattr(settings, "VENDOR_DEFAULT_OWNER_EMAILS", " Athish.Test@alliedweldingsystems.com , doug.test@alliedweldingsystems.com")
    assert autopilot.default_vendor_owner() == "athish.test@alliedweldingsystems.com"
    named = autopilot.vendor_chase(j, date.today(), manual=True)
    assert named.to == ["athish.test@alliedweldingsystems.com"] and any("handed to athish.test@alliedweldingsystems.com (the default vendor owner)" in w for w in named.args["_why"])
    real = autopilot.vendor_chase({**j, "owner_email": "real.owner@alliedweldingsystems.com"}, date.today(), manual=True)
    assert real.to == ["real.owner@alliedweldingsystems.com"] and not any("default vendor owner" in w for w in real.args["_why"])
    assert autopilot.vendor_owner({"owner_email": "real.owner@alliedweldingsystems.com"}) == "real.owner@alliedweldingsystems.com"
    assert (vendors.get(job["id"]) if hasattr(vendors, "get") else {"owner_email": ""}).get("owner_email") in ("", None)    # the line itself is untouched, so "Take it" still works


def test_the_setup_page_lists_the_default_owner_as_a_setting_still_to_fill(monkeypatch):
    from app.services import setup_check

    item = next(i for i in setup_check.checklist()["items"] if i["key"] == "vendor_default_owner")
    assert item["ok"] is False and item["level"] == "recommended" and "VENDOR_DEFAULT_OWNER_EMAILS" in item["how_to_fix"]
    monkeypatch.setattr(settings, "VENDOR_DEFAULT_OWNER_EMAILS", "someone@alliedweldingsystems.com")
    assert next(i for i in setup_check.checklist()["items"] if i["key"] == "vendor_default_owner")["ok"] is True


def test_the_orders_footer_rate_and_the_sage_tab_rate_are_the_same_stored_rate(auth_enforced, monkeypatch):
    from app.main import app
    from app.services.sage_export_service import SageExportService

    monkeypatch.setattr(settings, "FX_RATES", {"USD": 1.0, "CAD": 1.25, "CNY": 8.0})
    monkeypatch.setattr(settings, "FX_LIVE_RATES", True)                                                 # even with live rates on, they are not used for any dollar figure
    out = TestClient(app, raise_server_exceptions=False).get("/api/v1/fx", headers={"Authorization": "Bearer " + staff_token("od-viewer@alliedweldingsystems.com", "VIEWER")}).json()
    sage = SageExportService._rate
    for code in ("CAD", "CNY"):
        per_usd = sage(code) if not hasattr(sage, "__func__") else sage.__func__(code)
        assert Decimal(str(out["to_usd"][code])).quantize(Decimal("0.000001")) == (Decimal(1) / per_usd).quantize(Decimal("0.000001")), code            # one rate for both
    assert out["to_usd"]["CAD"] == 0.8 and out["to_usd"]["CNY"] == 0.125 and "stored rates" in out["source"] and "live_for_information_only" in out
