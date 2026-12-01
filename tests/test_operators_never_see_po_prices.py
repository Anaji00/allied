"""The owner's rule: an operator may create and edit a purchase order but never sees its prices or totals (nor does a view-only sign-in): null on every route that returns one, and no PDF or bill match. Temporary database."""
import pytest
from fastapi.testclient import TestClient

from app.services.coordination import jobs, purchase_orders, rfqs
from tests.conftest import staff_token

BOSS = {"email": "boss.noprice@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"np-{role.lower()}@alliedweldingsystems.com", role)}


def _job():
    import uuid

    r = rfqs.create({"customer": "NoPrice Co", "subject": f"np {uuid.uuid4().hex[:5]}"}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    return j


def _prices_hidden(po):
    return po["total"] is None and all(ln.get("unit_cost") is None and ln.get("amount") is None for ln in po["lines"])


def test_an_operator_creates_and_edits_a_po_and_every_answer_hides_the_prices(client):
    j = _job()
    made = client.post(f"/api/v1/jobs/{j['id']}/purchase-orders", json={"vendor": "NoPriceVendor A", "lines": [{"description": "plate", "quantity": 2, "unit_cost": 300}]}, headers=H("OPERATOR"))
    assert made.status_code == 200 and _prices_hidden(made.json()) and made.json()["lines"][0]["description"] == "plate"
    pid = made.json()["id"]
    edited = client.patch(f"/api/v1/purchase-orders/{pid}", json={"lines": [{"description": "plate", "quantity": 3, "unit_cost": 310}], "terms": "Net 30"}, headers=H("OPERATOR"))
    assert edited.status_code == 200 and _prices_hidden(edited.json()) and edited.json()["terms"] == "Net 30"
    po = purchase_orders.get(pid)
    assert po["total"] == pytest.approx(930.0)                                           # the figures were accepted and stored, just never shown back
    for path in (f"/api/v1/purchase-orders/{pid}", f"/api/v1/jobs/{j['id']}/purchase-orders"):
        body = client.get(path, headers=H("OPERATOR")).json()
        assert _prices_hidden(body if isinstance(body, dict) else body[0])
    job = client.get(f"/api/v1/jobs/{j['id']}", headers=H("OPERATOR")).json()
    assert all(p.get("total") is None for p in job["purchase_orders"])
    listed = client.get("/api/v1/purchase-orders", headers=H("OPERATOR")).json()
    rows = listed if isinstance(listed, list) else listed.get("items", listed)
    assert all(r.get("total") is None for r in rows if isinstance(r, dict) and "total" in r)
    for call in (lambda: client.patch(f"/api/v1/purchase-orders/{pid}/customs", json={"lines": []}, headers=H("OPERATOR")), lambda: client.post(f"/api/v1/purchase-orders/{pid}/acknowledge", headers=H("OPERATOR"))):
        r = call()
        if r.status_code == 200:
            assert _prices_hidden(r.json())


def test_the_po_pdf_and_the_bill_match_show_money_so_they_are_for_managers_and_administrators_only(client):
    j = _job()
    pid = purchase_orders.create(j["id"], "NoPriceVendor B", BOSS, lines=[{"description": "bar", "quantity": 1, "unit_cost": 50}])["id"]
    for role in ("OPERATOR", "VIEWER"):
        assert client.get(f"/api/v1/purchase-orders/{pid}/pdf", headers=H(role)).status_code == 403
        assert client.get(f"/api/v1/purchase-orders/{pid}/bill-match", headers=H(role)).status_code == 403
    for role in ("MANAGER", "ADMIN"):
        pdf = client.get(f"/api/v1/purchase-orders/{pid}/pdf", headers=H(role))
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        assert client.get(f"/api/v1/purchase-orders/{pid}/bill-match", headers=H(role)).status_code == 200


def test_managers_and_administrators_still_see_every_price(client):
    j = _job()
    pid = purchase_orders.create(j["id"], "NoPriceVendor C", BOSS, lines=[{"description": "pipe", "quantity": 2, "unit_cost": 25}])["id"]
    for role in ("MANAGER", "ADMIN"):
        po = client.get(f"/api/v1/purchase-orders/{pid}", headers=H(role)).json()
        assert po["total"] == pytest.approx(50.0) and po["lines"][0]["unit_cost"] is not None
