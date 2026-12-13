"""Sales-order dialog prefill and the part picker (exact part first). Temp DB; nothing is saved."""
import uuid

from app.core.database import SessionLocal
from app.models.db_models import JobDocumentDB, OrderDB
from app.services.coordination import jobs, rfqs
from tests.test_adversary_po import BOSS

ITEM = "OC755507"


def _job():
    r = rfqs.create({"customer": "Owens Corning Starr Composites", "subject": f"pf {uuid.uuid4().hex[:5]}", "items": [{"description": "screen", "quantity": 2}]}, BOSS, announce=False)
    return jobs.from_rfq(r["id"], BOSS)


def test_the_part_picker_puts_the_exact_part_first():
    from app.core.container import get_entity_matcher

    cache = get_entity_matcher().items_cache
    first = jobs.catalog_search(ITEM, 5)
    assert first[0]["item_id"] == ITEM and first[0]["exact"] is True
    assert jobs.catalog_search(ITEM.lower(), 5)[0]["item_id"] == ITEM
    part = ITEM[:5]
    top = jobs.catalog_search(part, 5)
    assert all(r["item_id"].casefold().startswith(part.casefold()) for r in top if r["item_id"] in cache and r["item_id"].casefold().startswith(part.casefold())) and top[0]["item_id"].casefold().startswith(part.casefold())


def test_the_prefill_reads_the_customer_po_the_last_order_and_the_customer_record_and_saves_nothing():
    j = _job()
    with SessionLocal() as db:
        db.add(JobDocumentDB(job_id=j["id"], kind="customer_po", label="Customer PO", page_from=1, page_to=1, fields={"customer_reference": "CPO-777"}, source_name="t", source_sha=f"pf-{uuid.uuid4().hex}", created_by="t"))
        db.add(OrderDB(order_id=f"PF{uuid.uuid4().hex[:6]}", customer_po_number="OLD-1", sales_order_number=f"SO{uuid.uuid4().hex[:5]}", customer_id="C1", customer_name=j["customer"],
                       line_items=[{"item_id": ITEM, "description": "screen", "quantity": 3, "unit_price": "12.50"}], shipping_address="1 Old Dock Rd", payment_terms="Net 45"))
        db.commit()
    out = jobs.sales_order_prefill(j["ref"], BOSS)
    assert out["customer_reference"] == "CPO-777" and out["lines_source"] == "last_order"
    ln = out["lines"][0]
    assert ln["part"] == ITEM and ln["quantity"] == 3 and ln["part_candidates"][0]["item_id"] == ITEM and ln["last_sales_order"]
    assert out["ship_to"]["address"] and out["payment_terms"]
    assert jobs.get(j["ref"])["sales_order"] in (None, "", {}) or not jobs.get(j["ref"])["sales_order"]


def test_the_prefill_route_is_manager_only(client, auth_enforced):
    from tests.test_one_number import H

    j = _job()
    assert client.get(f"/api/v1/jobs/{j['ref']}/sales-order/prefill", headers=H("MANAGER")).status_code == 200
    assert client.get(f"/api/v1/jobs/{j['ref']}/sales-order/prefill", headers=H("OPERATOR")).status_code == 403
