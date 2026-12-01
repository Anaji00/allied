"""The master vendor list is the only source of a vendor's name, address, payment terms and email. A temporary MASTER_VENDORS_PATH is used; the real file is never read or written."""
import os
import re
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import master_vendors
from app.services.agent_memory_cache import AgentMemoryCache
from app.services.coordination import jobs, purchase_orders, rfqs
from tests.conftest import staff_token

HEADER = "vendor_id,vendor_name,vendor_address,payment_terms,email,phone,po_special_instructions\n"
OLD = ("orders@nibrockwear.com", "export@zibosupereal.com", "industrial@kwsmfg.com", "operations@alliedweldingsystems.com")
BOSS = {"email": "boss.mv@alliedweldingsystems.com", "role": "MANAGER"}


def _write(path: Path, rows: str, bump: int = 0):
    path.write_text(HEADER + rows, encoding="utf-8")
    if bump:
        st = path.stat()
        os.utime(path, (st.st_atime + bump, st.st_mtime + bump))


@pytest.fixture()
def master(tmp_path, monkeypatch):
    p = tmp_path / "master_vendors.csv"
    _write(p, 'NIBROCK,"Nibrock Wear Inc",1 Main St,Net 30,dparker@nibrock-new.test,555-0100,\nZIBO,Zibo Supereal,Shandong,Net 60,,,\nEXTRA,Extra Metals,2 Side St,Net 15,sales@extra-metals.test,,\n')
    monkeypatch.setattr(settings, "MASTER_VENDORS_PATH", p)
    return p


def test_the_master_list_replaces_the_old_hard_coded_address_and_adds_its_own_fields(master):
    cache = AgentMemoryCache()
    nib = cache.get_vendor_context("nibrock")                                                   # any case
    assert nib["contact_email"] == "dparker@nibrock-new.test" and nib["name"] == "Nibrock Wear Inc" and nib["address"] == "1 Main St" and nib["payment_terms"] == "Net 30"
    assert nib["lead_time_days"] == 10 and nib["blind_ship_rules"].startswith("Strict")      # the fields only the cache has are kept
    assert cache.get_vendor_context("Nibrock")["contact_email"] == cache.get_vendor_context("NIBROCK")["contact_email"]


def test_no_email_in_the_master_list_means_an_empty_address_never_a_stale_one(master):
    z = AgentMemoryCache().get_vendor_context("ZIBO")
    assert z["contact_email"] == "" and "zibosupereal" not in str(z)
    k = AgentMemoryCache().get_vendor_context("KWS")                                          # not on this temporary master list at all: no address
    assert k["contact_email"] == "" and "kwsmfg" not in str(k)


def test_a_vendor_only_on_the_master_list_appears_with_master_fields_only(master):
    allv = AgentMemoryCache().get_all_vendors()
    extra = allv["EXTRA"]
    assert extra["contact_email"] == "sales@extra-metals.test" and extra["name"] == "Extra Metals" and "lead_time_days" not in extra and "category" not in extra
    assert {"NIBROCK", "ZIBO", "KWS", "STOCK", "EXTRA"} <= set(allv)


def test_editing_the_master_file_changes_the_answer_without_a_restart(master):
    assert AgentMemoryCache().get_vendor_context("EXTRA")["contact_email"] == "sales@extra-metals.test"
    _write(master, "EXTRA,Extra Metals,2 Side St,Net 15,new.person@extra-metals.test,,\n", bump=5)
    assert AgentMemoryCache().get_vendor_context("EXTRA")["contact_email"] == "new.person@extra-metals.test"
    assert AgentMemoryCache().get_vendor_context("NIBROCK")["contact_email"] == ""            # gone from the list: no remembered address


def test_the_cache_vendors_route_never_returns_a_hard_coded_address(master):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/api/v1/cache/vendors", headers={"Authorization": "Bearer " + staff_token("mv-op@alliedweldingsystems.com", "OPERATOR")})
    assert r.status_code == 200 and not any(o in r.text for o in OLD) and "dparker@nibrock-new.test" in r.text


def test_no_email_address_is_written_in_the_cache_module():
    src = (Path(__file__).resolve().parents[1] / "app" / "services" / "agent_memory_cache.py").read_text(encoding="utf-8")
    assert "@" not in src and "contact_email\": \"" not in src


def test_the_draft_recipient_helpers_read_the_same_master_list(master):
    from app.services import ai_vendor_reply, vendor_price_request

    assert master_vendors.email_for("Nibrock Wear Inc") == "dparker@nibrock-new.test" == vendor_price_request._master_email("NIBROCK WEAR INC.") == ai_vendor_reply._vendor_email("nibrock")
    assert vendor_price_request._master_email("Zibo Supereal") == "" and vendor_price_request._master_email("Nobody Co") == ""


def _approved_po(tag, vendor, email):
    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test", "items": [{"description": "Liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], vendor, BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 10}])
    purchase_orders.update(po["id"], {"vendor_email": email} if email else {}, BOSS)
    return purchase_orders.approve(po["id"], BOSS)


def test_a_po_whose_saved_address_differs_from_the_master_shows_the_mismatch_and_is_not_queued(master):
    tag = uuid.uuid4().hex[:5]
    po = _approved_po(tag, "Nibrock Wear Inc", "stale.address@old-nibrock.test")
    shown = purchase_orders.get(po["id"])
    assert shown["master_vendor_email"] == "dparker@nibrock-new.test" and shown["vendor_email_mismatch"] is True and shown["vendor_email"] == "stale.address@old-nibrock.test"
    with pytest.raises(jobs.JobError) as e:
        purchase_orders.email_draft(po["id"], BOSS)
    assert "stale.address@old-nibrock.test" in str(e.value) and "dparker@nibrock-new.test" in str(e.value) and "Nothing was queued" in str(e.value)


def test_a_po_with_no_saved_address_uses_the_master_list_and_one_that_agrees_is_fine(master):
    tag = uuid.uuid4().hex[:5]
    blank = _approved_po(tag, "Extra Metals", "")
    queued = purchase_orders.email_draft(blank["id"], BOSS)
    assert purchase_orders.get(blank["id"])["vendor_email"] == "sales@extra-metals.test" and queued
    same = _approved_po(tag + "b", "Nibrock Wear Inc", "DParker@Nibrock-New.test")
    assert purchase_orders.get(same["id"])["vendor_email_mismatch"] is False
