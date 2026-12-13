"""New-order currency box, and the shipment 'which order' picker. Temp DB only; nothing is sent."""
import uuid

from app.core.database import SessionLocal
from app.models.db_models import OrderDB
from tests.test_walkthrough_batch import H


def _order(pos):
    so = f"6{uuid.uuid4().int % 10**6}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"P{uuid.uuid4().hex[:8]}", customer_po_number=f"CP-{so}", sales_order_number=so, customer_id="C", customer_name="Picker Customer", status="NEW", currency="USD",
                       line_items=[], purchase_orders=pos))
        db.commit()
    return so


def test_picker_lists_orders_with_their_vendor_pos_and_no_money(client, auth_enforced):
    so = _order({"NIBROCK": "7100001", "ACME": "7100002"})
    r = client.get("/api/v1/shipments/orders", params={"q": so}, headers=H("OPERATOR"))
    assert r.status_code == 200
    row = r.json()["orders"][0]
    assert row["sales_order_number"] == so and {p["reference"] for p in row["vendor_pos"]} == {"PO 7100001", "PO 7100002"}
    assert not any("revenue" in k or "price" in k or "total" in k for k in row)
    assert client.get("/api/v1/shipments/orders", headers=H("VIEWER")).status_code == 403


def test_a_shipment_for_an_order_takes_the_vendor_po_as_its_reference(client, auth_enforced):
    one = _order({"NIBROCK": "7100011"})
    r = client.post("/api/v1/shipments", json={"order": one, "forwarder": "FwdCo"}, headers=H("OPERATOR"))
    assert r.status_code == 200 or r.status_code == 201, r.text
    assert r.json()["reference"] == "PO 7100011"
    two = _order({"NIBROCK": "7100021", "ACME": "7100022"})
    bad = client.post("/api/v1/shipments", json={"order": two, "forwarder": "FwdCo"}, headers=H("OPERATOR"))
    assert bad.status_code == 400 and "which vendor" in bad.text.lower()
    ok = client.post("/api/v1/shipments", json={"order": two, "order_vendor": "acme", "forwarder": "FwdCo"}, headers=H("OPERATOR"))
    assert ok.json()["reference"] == "PO 7100022"
    assert client.post("/api/v1/shipments", json={"order": "0000000", "forwarder": "F"}, headers=H("OPERATOR")).status_code == 400


def test_an_unsupported_order_currency_is_refused_in_plain_words(client, auth_enforced):
    r = client.post("/api/v1/orders/process", json={"customer_name": "10221", "customer_po_number": f"CUR-{uuid.uuid4().hex[:6]}", "shipping_address": "1 A St, Houston, TX 77001", "currency": "XYZ",
                                                    "line_items": [{"raw_item_text": "OC755507", "quantity": 1, "unit_price": "10.00"}]}, headers=H("OPERATOR"))
    assert r.status_code == 400 and "Currency XYZ is not supported" in r.text, r.text
