"""One helper sets a PO's total against the vendor's quotation (purchase_orders.quote_check). Temp DB only."""
import uuid

from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def _job_with_quote(total, lines_cost, currency="USD"):
    from app.services.coordination import jobs, purchase_orders, rfqs

    r = rfqs.create({"customer": "Quote Co", "subject": f"qt {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    jobs.record_vendor_quote(j["ref"], "Quote Vendor Ltd", {"total": total, "currency": currency, "date": "2026-12-01"}, BOSS)
    po = purchase_orders.for_job(j["id"])[0]
    return j, po


def test_quote_check_matches_and_differs(client, auth_enforced):
    from app.services.coordination import purchase_orders

    j, po = _job_with_quote("200.00", 100)
    pid = po["id"] if po else None
    assert pid
    purchase_orders.update(pid, {"lines": [{"description": "liner", "quantity": 2, "unit_cost": 100, "revision": "A"}]}, BOSS)
    h = {"Authorization": "Bearer " + staff_token(BOSS["email"], "MANAGER")}
    d = client.get(f"/api/v1/purchase-orders/{pid}", headers=h).json()
    assert d["quote_total"] == 200.0 and d["quote_matches"] is True and d["quote_note"] is None
    purchase_orders.update(pid, {"lines": [{"description": "liner", "quantity": 2, "unit_cost": 110, "revision": "A"}]}, BOSS)
    d = client.get(f"/api/v1/purchase-orders/{pid}", headers=h).json()
    assert d["quote_matches"] is False and d["quote_difference"] == 20.0 and "200.00" in d["quote_note"]
    op = client.get(f"/api/v1/purchase-orders/{pid}", headers={"Authorization": "Bearer " + staff_token(OP["email"], "OPERATOR")}).json()
    assert op["total"] is None and op["quote_total"] is None and op["quote_note"] is None and op["quote_difference"] is None


def test_quote_check_other_currency_is_not_compared(client, auth_enforced):
    from app.services.coordination import purchase_orders

    j, po = _job_with_quote("200.00", 100, currency="CNY")
    purchase_orders.update(po["id"], {"currency": "USD", "lines": [{"description": "liner", "quantity": 2, "unit_cost": 100, "revision": "A"}]}, BOSS)
    d = purchase_orders.get(po["id"])
    assert d["quote_matches"] is None and d["quote_note"]
