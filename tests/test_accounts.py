"""Company pages: list, one company (people, open jobs and quotes, orders), and the merged timeline; money only for managers. Temporary database; the master lists are patched with a fake company; read only."""
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import ItemUpdateDB, MailLogDB, OrderDB, RfqDB, VendorContactDB
from app.services.coordination import jobs, rfqs
from tests.conftest import staff_token

BOSS = {"email": "boss.acct@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"acct-{role.lower()}@alliedweldingsystems.com", role)}


@pytest.fixture()
def company(monkeypatch):
    tag = uuid.uuid4().hex[:5]
    name = f"Quarry Steel {tag}"
    cid = f"C-{tag}"
    cache = get_entity_matcher().customers_cache
    monkeypatch.setitem(cache, cid, {"customer_name": name, "email": f"buyer@quarry-{tag}.test", "phone": "555-0100", "contact_name": "Dana Buyer"})
    r = rfqs.create({"customer": name, "subject": f"liners {tag}", "contact_email": f"quotes@quarry-{tag}.test", "items": [{"description": "Liner plate", "quantity": 4}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    so = f"8{uuid.uuid4().int % 10**5:05d}"
    with SessionLocal() as db:
        db.query(RfqDB).filter(RfqDB.id == r["id"]).update({"quote_amount": 1234.5, "quote_number": f"Q-{tag}", "quoted_at": datetime.now(timezone.utc), "status": "QUOTE_SENT"})
        db.add(OrderDB(order_id=f"A{tag}", customer_po_number=f"PO-{tag}", sales_order_number=so, customer_id=cid, customer_name=name, total_revenue=5000, total_expense=3000, gross_margin_pct=40,
                       status="PROCESSING", line_items=[]))
        db.add(VendorContactDB(name="Sam Shipping", company=name, email=f"shipping@quarry-{tag}.test"))
        db.add(MailLogDB(message_id=f"<m-{tag}@x>", folder="INBOX", sender=f"quotes@quarry-{tag}.test", subject=f"Re: liners {tag}", direction="in", category="rfq", outcome="LOGGED_ONLY",
                         received_at=datetime.now(timezone.utc)))
        db.add(ItemUpdateDB(item_type="rfq", item_ref=r["number"], author_email=BOSS["email"], author_name="Boss", body="Call them Friday"))
        db.commit()
    return {"id": f"customer:{cid}", "name": name, "tag": tag, "rfq": r["number"], "job": j["ref"], "so": so}


def test_the_list_and_the_filter_find_the_company_with_counts(client, company):
    out = client.get("/api/v1/accounts", params={"q": company["tag"]}, headers=H("OPERATOR")).json()
    mine = next(i for i in out["items"] if i["id"] == company["id"])
    assert mine["kind"] == "customer" and mine["name"] == company["name"] and mine["open_jobs"] >= 1 and mine["open_quotes"] >= 1 and mine["open_orders"] >= 1
    assert client.get("/api/v1/accounts", params={"kind": "vendor"}, headers=H("OPERATOR")).status_code == 200
    assert client.get("/api/v1/accounts", params={"kind": "bogus"}, headers=H("OPERATOR")).status_code == 422
    assert client.get("/api/v1/accounts").status_code in (401, 403)
    assert client.get("/api/v1/accounts", headers=H("VIEWER")).status_code == 403


def test_one_company_has_its_people_open_jobs_quotes_and_orders(client, company):
    d = client.get(f"/api/v1/accounts/{company['id']}", headers=H("OPERATOR")).json()
    emails = {p["email"] for p in d["people"]}
    assert {f"buyer@quarry-{company['tag']}.test", f"shipping@quarry-{company['tag']}.test", f"quotes@quarry-{company['tag']}.test"} <= emails
    assert any(j["ref"] == company["job"] for j in d["open_jobs"]) and any(q["number"] == company["rfq"] for q in d["open_quotes"])
    assert any(o["sales_order_number"] == company["so"] for o in d["open_orders_list"])
    assert d["can_see_money"] is False and all(q["amount"] is None for q in d["open_quotes"]) and all(o["amount"] is None and o["margin_pct"] is None for o in d["open_orders_list"])
    assert "1234" not in str(d) and "5000" not in str(d)


def test_money_shows_for_managers_only(client, company):
    mg = client.get(f"/api/v1/accounts/{company['id']}", headers=H("MANAGER")).json()
    assert mg["can_see_money"] is True
    assert next(q for q in mg["open_quotes"] if q["number"] == company["rfq"])["amount"] == "1234.50"
    o = next(o for o in mg["open_orders_list"] if o["sales_order_number"] == company["so"])
    assert o["amount"] == "5000.00" and o["margin_pct"] == "40.0"
    ad = client.get(f"/api/v1/accounts/{company['id']}/timeline", headers=H("ADMIN")).json()
    assert any(e["amount"] for e in ad["events"])
    op = client.get(f"/api/v1/accounts/{company['id']}/timeline", headers=H("OPERATOR")).text
    assert "1234" not in op and "5000" not in op


def test_the_timeline_merges_emails_jobs_quotes_orders_and_notes_newest_first(client, company):
    t = client.get(f"/api/v1/accounts/{company['id']}/timeline", headers=H("OPERATOR")).json()
    kinds = {e["kind"] for e in t["events"]}
    assert {"email", "job", "quote", "order", "note"} <= kinds
    dated = [e["at"] for e in t["events"] if e["at"]]
    assert dated == sorted(dated, reverse=True)
    only = client.get(f"/api/v1/accounts/{company['id']}/timeline", params={"kinds": "email"}, headers=H("OPERATOR")).json()
    assert only["events"] and {e["kind"] for e in only["events"]} == {"email"}
    assert client.get(f"/api/v1/accounts/{company['id']}/timeline", params={"limit": 1}, headers=H("OPERATOR")).json()["count"] == 1


def test_unknown_or_badly_written_ids_are_a_plain_404(client):
    assert client.get("/api/v1/accounts/customer:nope-123", headers=H("OPERATOR")).status_code == 404
    assert client.get("/api/v1/accounts/whatever", headers=H("OPERATOR")).status_code == 404
    assert client.get("/api/v1/accounts/bogus:1/timeline", headers=H("OPERATOR")).status_code == 404


def test_plants_come_from_the_equipment_register_and_show_in_the_timeline(client, company, monkeypatch):
    from types import SimpleNamespace

    from app.services.sales_service import SalesService

    eq = [SimpleNamespace(plant_location="North Plant", days_remaining=10), SimpleNamespace(plant_location="North Plant", days_remaining=200), SimpleNamespace(plant_location="South Plant", days_remaining=90)]
    monkeypatch.setattr(SalesService, "get_predictive_equipment", lambda self, customer_id=None: eq)
    d = client.get(f"/api/v1/accounts/{company['id']}", headers=H("OPERATOR")).json()
    north = next(p for p in d["plants"] if p["plant"] == "North Plant")
    assert north == {"plant": "North Plant", "equipment": 2, "due_soon": 1, "soonest_days": 10} and next(p for p in d["plants"] if p["plant"] == "South Plant")["due_soon"] == 0
    t = client.get(f"/api/v1/accounts/{company['id']}/timeline", params={"kinds": "reorder"}, headers=H("OPERATOR")).json()
    assert len(t["events"]) == 1 and "North Plant" in t["events"][0]["title"] and t["events"][0]["upcoming"] is True


def test_a_vendor_and_a_carrier_page_open(client, monkeypatch):
    tag = uuid.uuid4().hex[:5]
    vendor = f"Zibo Metals {tag}"
    monkeypatch.setitem(get_entity_matcher().vendors_cache, f"V-{tag}", {"vendor_name": vendor, "email": f"q@zibo-{tag}.test", "phone": ""})
    d = client.get(f"/api/v1/accounts/vendor:V-{tag}", headers=H("OPERATOR"))
    assert d.status_code == 200 and d.json()["kind"] == "vendor" and d.json()["name"] == vendor
    assert client.get(f"/api/v1/accounts/vendor:V-{tag}/timeline", headers=H("OPERATOR")).status_code == 200
    from app.services.coordination import shipments

    shipments.create({"reference": f"PO {tag}", "mode": "SEA", "forwarder": f"Pacific Bridge {tag}", "container_no": f"ACCU{tag[:4].upper()}1", "origin": "Qingdao", "destination": "Houston"}, BOSS)
    ca = next(i for i in client.get("/api/v1/accounts", params={"kind": "carrier", "q": tag}, headers=H("OPERATOR")).json()["items"] if "Pacific Bridge" in i["name"])
    cd = client.get(f"/api/v1/accounts/{ca['id']}", headers=H("OPERATOR")).json()
    assert cd["kind"] == "carrier" and any(s["container_no"].startswith("ACCU") for s in cd["open_shipments"])
    assert any(e["kind"] == "shipment" for e in client.get(f"/api/v1/accounts/{ca['id']}/timeline", headers=H("OPERATOR")).json()["events"])


def test_contacts_rows_carry_the_account_id_that_opens_the_company_page(client, company):
    rows = client.get("/api/v1/contacts", params={"kind": "customer", "q": company["tag"]}, headers=H("OPERATOR")).json()["items"]
    mine = next(r for r in rows if r["name"] == company["name"])
    assert mine["account_id"] == company["id"]
    assert client.get(f"/api/v1/accounts/{mine['account_id']}", headers=H("OPERATOR")).status_code == 200
    for kind in ("vendor", "carrier"):
        for r in client.get("/api/v1/contacts", params={"kind": kind}, headers=H("OPERATOR")).json()["items"][:20]:
            assert r["account_id"] is None or client.get(f"/api/v1/accounts/{r['account_id']}", headers=H("OPERATOR")).status_code == 200
