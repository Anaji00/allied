"""Copilot round 4: find a part by number or words (read-only, no money for operators and viewers). Fake catalogue, temporary database only."""
import uuid

import pytest

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import JobDB, OrderDB, PurchaseOrderDB
from app.services.assistant import tools as _t  # noqa: F401  (loads tools before find_tools)
from app.services.assistant import find_tools
from tests.test_board_changes import BOSS, OP  # noqa: F401

VIEWER = {"email": "viewer-r4@alliedweldingsystems.com", "role": "VIEWER"}
TAG = uuid.uuid4().hex[:6].upper()
PART = f"LNR-{TAG}-12"


@pytest.fixture()
def parts(monkeypatch):
    monkeypatch.setattr(get_entity_matcher(), "items_cache", {
        PART: {"item_id": PART, "description": "Mill liner plate 12in", "base_price": "345.00", "standard_cost": "210.00", "uom": "EA",
               "preferred_vendor": "ZIBO", "stock_on_hand": "4"},
        "OTH-1": {"item_id": "OTH-1", "description": "Bolt", "base_price": "1.00", "standard_cost": "0.50", "uom": "EA"}})
    with SessionLocal() as db:
        if db.query(JobDB).filter(JobDB.ref == f"JOB-{TAG}").first():
            return PART
        db.add(OrderDB(order_id=uuid.uuid4().hex[:8], customer_po_number=f"CPO-{TAG}", sales_order_number=f"SO-{TAG}", customer_id="c1", customer_name="Acme Steel",
                       status="RECEIVED", line_items=[{"item_id": PART, "quantity": 6, "unit_price": 345, "unit_cost": 210}]))
        job = JobDB(ref=f"JOB-{TAG}", title="Liners", customer="Acme Steel")
        db.add(job)
        db.flush()
        db.add(PurchaseOrderDB(job_id=job.id, po_number=f"PO-{TAG}", vendor="ZIBO", status="SENT", lines=[{"qty": 6, "item": PART, "unit_cost": 210, "amount": 1260}]))
        db.commit()
    return PART


def test_exact_part_number_any_punctuation_and_where_used(parts):
    for typed in (PART, PART.lower(), PART.replace("-", " "), PART.replace("-", "")):
        out = find_tools.find_part({"part": typed}, BOSS)
        assert PART in out and f"CPO-{TAG}" in out and f"PO-{TAG}" in out and "Source:" in out



def test_manager_sees_list_price_and_cost(parts):
    out = find_tools.find_part({"part": PART}, BOSS)
    assert "345.00" in out and "210.00" in out


@pytest.mark.parametrize("who", [OP, VIEWER])
def test_operator_and_viewer_never_read_a_price_or_cost(parts, who):
    out = find_tools.find_part({"part": PART}, who)
    for n in ("345", "210", "1260", "unit_price", "unit cost", "list price", "cost "):
        assert n not in out
    assert "Mill liner plate" in out and "managers" in out


def test_viewer_gets_no_vendor_stock_or_po(parts):
    out = find_tools.find_part({"part": PART}, VIEWER)
    assert "ZIBO" not in out and "on hand" not in out and "[PO]" not in out
    assert f"CPO-{TAG}" in out                                   # the customer order is the same level as search shows a viewer


def test_find_by_words_and_unknown_part(parts):
    assert PART in find_tools.find_part({"part": "liner plate"}, OP)
    assert "No part" in find_tools.find_part({"part": "ZZZ-NOPE-99"}, OP)
    with pytest.raises(ValueError):
        find_tools.find_part({"part": "a"}, OP)


def test_part_search_is_offered_and_read_only():
    from app.services.assistant import tools
    t = tools.TOOLS["find_part"]
    assert not t.write and "find_part" in tools.for_message(OP, "what is part LNR-12")
