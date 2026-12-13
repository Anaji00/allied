"""Notifications, price memory, vendor scorecard, file classification. Temp DB; nothing is sent."""
import uuid
from datetime import timedelta

from app.core.database import SessionLocal
from app.models.db_models import PurchaseOrderDB, VendorJobDB
from app.services import price_memory
from app.services.coordination import rfqs
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP
from tests.test_po_sent_by_hand import _setup


def H(email, role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def test_price_memory_flags_lines_above_last_price_and_hides_from_operators(client, auth_enforced):
    ref, po = _setup()                                                           # approved PO to Hand Vendor Ltd: liner at 100
    from app.services.coordination import jobs, purchase_orders

    r = rfqs.create({"customer": "Price Co", "subject": f"pm {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 1}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    jobs.approve_design(j["ref"], BOSS)
    new = purchase_orders.create(j["ref"], "Hand Vendor Ltd", OP, lines=[{"description": "liner", "quantity": 1, "unit_cost": 130, "revision": "A"}])
    last = {x["part"]: x for x in price_memory.last_prices("Hand Vendor Ltd")}
    assert last["liner"]["unit_cost"] == 100 and last["liner"]["times_bought"] >= 1
    chk = client.get(f"/api/v1/price-memory/po/{new['id']}", headers=H(BOSS["email"], "MANAGER")).json()
    assert chk["flagged"] == 1 and chk["lines"][0]["change_pct"] == 30.0 and "30" in chk["flags"][0]
    assert client.get(f"/api/v1/price-memory/po/{new['id']}", params={"threshold": 50}, headers=H(BOSS["email"], "MANAGER")).json()["flagged"] == 0
    detail = client.get(f"/api/v1/purchase-orders/{new['id']}", headers=H(BOSS["email"], "MANAGER")).json()
    assert detail["price_check"]["flagged"] == 1
    assert "price_check" not in client.get(f"/api/v1/purchase-orders/{new['id']}", headers=H(OP["email"])).json()
    assert client.get("/api/v1/price-memory", headers=H(OP["email"])).status_code == 403
    assert client.get("/api/v1/price-memory", params={"vendor": "Hand Vendor"}, headers=H(BOSS["email"], "MANAGER")).json()["count"] >= 1


def test_vendor_scorecard_numbers_and_roles(client, auth_enforced):
    from app.services.coordination import vendors
    from app.services import lateness

    t = lateness.today()
    for i, (promised, shipped) in enumerate([(-20, -22), (-10, -5)]):                        # one on time, one 5 days late
        v = vendors.create({"vendor": "Card Vendor Ltd", "description": f"card {i}", "po_number": f"CV-{i}", "mode": "TRUCK", "ordered_on": (t - timedelta(days=40)).isoformat(),
                            "promised_on": (t + timedelta(days=promised)).isoformat()}, OP)
        with SessionLocal() as db:
            row = db.get(VendorJobDB, v["id"])
            row.shipped_on, row.acknowledged_on = (t + timedelta(days=shipped)).isoformat(), (t - timedelta(days=38)).isoformat()
            if i == 1:
                row.slips = 2
            db.commit()
    out = client.get("/api/v1/vendor-scorecard", headers=H(BOSS["email"], "MANAGER")).json()
    c = next(x for x in out["items"] if x["vendor"] == "Card Vendor Ltd")
    assert c["orders"] == 2 and c["finished"] == 2 and c["on_time_rate"] == 0.5 and c["avg_days_late"] == 5.0 and c["times_date_moved"] == 2
    assert c["avg_response_days"] == 2.0 and c["text"].startswith("Card Vendor Ltd: 50% on time")
    assert client.get("/api/v1/vendor-scorecard", headers=H(OP["email"])).status_code == 403


def test_notifications_dedupe_filter_and_read(client, auth_enforced):
    from app.core.database import SessionLocal as S
    from app.models.db_models import StaffContactDB

    to = "nt-me@alliedweldingsystems.com"
    with S() as db:
        db.add(StaffContactDB(email=to, name="Nia T", active=True))
        db.commit()
    for note in ("first thing", "second thing"):
        assert client.post("/api/v1/hand-offs", json={"to": to, "note": note}, headers=H(OP["email"])).status_code == 200
    out = client.get("/api/v1/notifications", headers=H(to)).json()
    keys = [i["key"] for i in out["items"]]
    assert out["unread"] == 2 and len(keys) == len(set(keys)) == 2 and all(i["kind"] == "handoff" for i in out["items"])
    assert not any(i["kind"] == "approval" for i in out["items"])                         # approvals are for managers
    assert client.post("/api/v1/notifications/read", json={"keys": [keys[0]]}, headers=H(to)).json()["unread"] == 1
    assert client.get("/api/v1/notifications", params={"unread_only": True}, headers=H(to)).json()["count" if False else "total"] == 2
    assert client.post("/api/v1/notifications/read-all", headers=H(to)).json()["unread"] == 0
    assert client.get("/api/v1/notifications", headers=H(to)).json()["unread"] == 0
    assert client.get("/api/v1/notifications", headers=H(OP["email"])).json()["unread"] == 0                # not shown to the sender
    assert client.get("/api/v1/notifications", headers=H("nt-v@alliedweldingsystems.com", "VIEWER")).json()["items"] == []


def test_file_classification_is_a_draft_a_person_confirms_and_nothing_is_filed(client, auth_enforced):
    from app.services import file_classifier

    assert file_classifier.classify("part-123-revB.dwg")["kind"] == "drawing"
    assert file_classifier.classify("IMG_4410.jpg")["kind"] == "photo"
    assert file_classifier.classify("scan.pdf", text="INVOICE 10442 amount due 1,200.00 remit to Allied")["kind"] == "invoice"
    assert file_classifier.classify("scan2.pdf", text="Bill of lading ... signed for by J. Smith")["kind"] == "delivery_paper"
    assert file_classifier.classify("scan3.pdf")["kind"] == "other"
    d = client.post("/api/v1/files/classify", json={"filename": "PO-9250.pdf", "text": "Purchase order number 9250"}, headers=H(OP["email"])).json()
    assert d["kind"] == "po" and d["confidence"] > 0.5 and d["why"] and d["auto_filed"] is False and d["customer_visible"] is False
    bad = client.post(f"/api/v1/files/classify/{d['id']}/confirm", json={"kind": "nonsense"}, headers=H(OP["email"]))
    assert bad.status_code == 422
    ok = client.post(f"/api/v1/files/classify/{d['id']}/confirm", json={"kind": "invoice"}, headers=H(OP["email"])).json()
    assert ok["changed_from_guess"] and ok["filed"] is False
    assert client.post(f"/api/v1/files/classify/{d['id']}/confirm", json={"kind": "po"}, headers=H(OP["email"])).status_code == 422
    assert client.post("/api/v1/files/classify", json={"filename": "x.pdf"}, headers=H("fc-v@alliedweldingsystems.com", "VIEWER")).status_code == 403
    assert client.post("/api/v1/files/classify", json={"file_id": 99999}, headers=H(OP["email"])).status_code == 404
