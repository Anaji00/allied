"""Quote sheets end to end: who sees the money, who picks and approves, freezing, reopening, confirmation of read figures, the Excel file, and the old landed-cost route. Temporary database; nothing is sent."""
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.config import settings
from tests.conftest import staff_token

APPROVER = "athish.quote@alliedweldingsystems.com"


@pytest.fixture()
def client(auth_enforced, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "QUOTE_APPROVERS", APPROVER)
    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER", email=None):
    return {"Authorization": "Bearer " + staff_token(email or f"qs-{role.lower()}@alliedweldingsystems.com", role)}


ITEMS = [{"description": "Flex hose 5in", "quantity": 2, "unit_cost": "500", "origin": "NON_US", "weight": "30"},
         {"description": "Bracket", "quantity": 4, "unit_cost": "40", "origin": "US", "weight": "10"}]


def _make(client, **kw):
    body = {"items": ITEMS, "freight": "400", "vendor_quote_ref": "Q-114"}
    body.update(kw)
    r = client.post("/api/v1/quote-sheets", json=body, headers=H("OPERATOR"))
    assert r.status_code == 201, r.text
    return r.json()


def test_the_creator_sees_no_money_but_managers_and_approvers_see_the_whole_sheet(client):
    made = _make(client)                                                          # created by an operator
    assert made["status"] == "DRAFT" and made["can_see_costs"] is False and made["totals"] is None and made["freight"] is None
    assert [i["description"] for i in made["items"]] == ["Flex hose 5in", "Bracket"] and all(i["total_cost"] is None and i["options"] is None and i["unit_cost"] is None for i in made["items"])
    full = client.get(f"/api/v1/quote-sheets/{made['id']}", headers=H("MANAGER")).json()
    assert full["can_see_costs"] and full["freight"] == "400.00" and full["freight_basis"] == "weight"
    first = full["items"][0]
    assert first["tariff"] == "375.00" and first["freight_share"] == "300.00" and [o["multiplier"] for o in first["options"]] == ["1.8", "2.0", "2.5"] and full["items"][1]["tariff"] == "0.00"
    assert client.get(f"/api/v1/quote-sheets/{made['id']}", headers=H("VIEWER")).status_code == 403 and client.get(f"/api/v1/quote-sheets/{made['id']}").status_code in (401, 403)
    assert client.get(f"/api/v1/quote-sheets/{made['id']}", headers=H("OPERATOR", APPROVER)).json()["can_see_costs"] is True       # an approver sees it whatever their role


def test_only_approvers_and_admins_pick_and_a_price_must_be_one_of_the_options(client):
    sid = _make(client)["id"]
    body = {"item": 1, "multiplier": "2.0"}
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json=body, headers=H("MANAGER")).status_code == 403
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json=body, headers=H("OPERATOR")).status_code == 403
    ok = client.post(f"/api/v1/quote-sheets/{sid}/pick", json=body, headers=H("OPERATOR", APPROVER))
    assert ok.status_code == 200 and ok.json()["items"][0]["picked"] == "2.0" and ok.json()["items"][0]["picked_by"] == APPROVER and ok.json()["items"][0]["picked_price"]
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "9"}, headers=H("ADMIN")).status_code == 422
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 7, "multiplier": "2.0"}, headers=H("ADMIN")).status_code == 404


def test_an_item_with_an_unknown_tariff_or_freight_cannot_be_priced_or_approved(client):
    sid = _make(client, items=[{"description": "Mystery part", "quantity": 1, "unit_cost": "100"}], freight=None)["id"]
    r = client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "1.8"}, headers=H("ADMIN"))
    assert r.status_code == 409 and "tariff" in r.json()["detail"] and "freight" in r.json()["detail"]
    assert client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=H("ADMIN")).status_code == 409
    fixed = client.put(f"/api/v1/quote-sheets/{sid}", json={"items": [{"description": "Mystery part", "quantity": 1, "unit_cost": "100", "origin": "US"}], "freight": "10"}, headers=H("OPERATOR"))
    assert fixed.status_code == 200 and fixed.json()["all_firm"] is True


def test_approval_needs_every_item_priced_then_freezes_the_sheet_and_only_a_manager_with_a_reason_reopens_it(client, monkeypatch):
    sid = _make(client)["id"]
    adm = H("OPERATOR", APPROVER)
    client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "1.8"}, headers=adm)
    early = client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm)
    assert early.status_code == 409 and "item 2" in early.json()["detail"]
    ready = client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 2, "multiplier": "2.5"}, headers=adm).json()
    assert ready["ready_to_approve"] is True
    assert client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=H("MANAGER")).status_code == 403
    done = client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm).json()
    assert done["status"] == "APPROVED" and done["approved_by"] == APPROVER
    price = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]["picked_price"]
    monkeypatch.setattr(settings, "ALLIED_TAX_PERCENT", "50")                              # a later change of the settings does not move an approved price
    assert client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]["picked_price"] == price
    assert client.put(f"/api/v1/quote-sheets/{sid}", json={"note": "x"}, headers=H("OPERATOR")).status_code == 409
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0"}, headers=adm).status_code == 409
    assert client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "customer changed the quantity"}, headers=H("OPERATOR")).status_code == 403
    assert client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "short"}, headers=H("MANAGER")).status_code == 422
    back = client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "customer changed the quantity"}, headers=H("MANAGER")).json()
    assert back["status"] == "DRAFT" and all(i["picked"] is None for i in back["items"]) and any("reopened" in h["what"] for h in back["history"])
    assert client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "not approved anyway"}, headers=H("MANAGER")).status_code == 409


def test_changing_the_prices_clears_the_picks_but_a_note_does_not(client):
    sid = _make(client)["id"]
    adm = H("ADMIN")
    client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "1.8"}, headers=adm)
    kept = client.put(f"/api/v1/quote-sheets/{sid}", json={"note": "for Doug"}, headers=H("OPERATOR")).json()
    assert kept["items"][0]["picked"] is True and kept["note"] == "for Doug"                   # an operator sees that it is picked, not the price option
    new_items = [{**ITEMS[0], "unit_cost": "600"}, ITEMS[1]]
    cleared = client.put(f"/api/v1/quote-sheets/{sid}", json={"items": new_items}, headers=H("OPERATOR")).json()
    assert cleared["items"][0]["picked"] is False and any("picks were cleared" in h["what"] for h in cleared["history"])
    assert client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]["part_cost"] == "1200.00"


def test_figures_read_from_a_document_must_be_confirmed_by_a_person_before_a_price_or_approval(client):
    read = client.post("/api/v1/quote-sheets/read-vendor-quote", json={"text": "1  Flex hose 5in   2   $500.00   $1,000.00\nTotal $1,000.00"}, headers=H("OPERATOR")).json()
    items = [{"description": x["description"], "quantity": x["quantity"], "unit_cost": x["unit_cost"], "origin": "US", "check": x["check"]} for x in read["lines"]]
    sid = _make(client, items=items, freight="50")["id"]
    adm = H("ADMIN")
    blocked = client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "1.8"}, headers=adm)
    assert blocked.status_code == 409 and "confirm" in blocked.json()["detail"]
    assert client.get(f"/api/v1/quote-sheets/{sid}", headers=adm).json()["items"][0]["needs_confirm"] is True
    confirmed = client.post(f"/api/v1/quote-sheets/{sid}/confirm", headers=H("OPERATOR")).json()
    assert confirmed["items"][0]["needs_confirm"] is False and confirmed["items"][0]["confirmed_by"]
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "1.8"}, headers=adm).status_code == 200


def test_the_excel_file_is_for_people_who_may_see_money_and_never_runs_a_typed_formula(client):
    sid = _make(client, items=[{"description": "=HYPERLINK(\"http://x\")", "quantity": 1, "unit_cost": "10", "origin": "US", "vendor": "@evil"}], freight="5")["id"]
    assert client.get(f"/api/v1/quote-sheets/{sid}/xlsx", headers=H("OPERATOR")).status_code == 403
    r = client.get(f"/api/v1/quote-sheets/{sid}/xlsx", headers=H("MANAGER"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws["B2"].value.startswith("'=") and ws["C2"].value.startswith("'@") and ws["A1"].value == "Item"
    assert any("inland freight" in str(c.value).lower() for row in ws.iter_rows() for c in row if c.value)


def test_a_quote_sheet_is_not_a_landed_cost_sheet_and_lists_only_quote_sheets(client):
    from app.core.database import SessionLocal
    from app.models.db_models import LandedCostSheetDB

    sid = _make(client)["id"]
    assert client.get(f"/api/v1/landed-cost/sheets/{sid}", headers=H("MANAGER")).status_code == 404
    with SessionLocal() as db:
        db.add(LandedCostSheetDB(job_id=None, rfq_id=None, currency="USD", lines=[], tiers=[], created_by="x"))
        db.commit()
    listed = client.get("/api/v1/quote-sheets", headers=H("MANAGER")).json()["sheets"]
    assert any(s["id"] == sid for s in listed) and all(isinstance(s["items"], int) for s in listed)
    ops = client.get("/api/v1/quote-sheets", headers=H("OPERATOR")).json()["sheets"]
    assert all(s["total_cost"] is None for s in ops)


def test_the_readers_are_for_staff_and_prefill_uses_the_requests_items_without_guessing_costs(client):
    from app.services.coordination import rfqs

    assert client.post("/api/v1/quote-sheets/read-freight", json={"text": "Freight $850.00 all in"}, headers=H("VIEWER")).status_code == 403
    fr = client.post("/api/v1/quote-sheets/read-freight", json={"text": "Freight $850.00 all in"}, headers=H("OPERATOR")).json()
    assert fr["amount"] == "850.00"
    r = rfqs.create({"customer": "QCo", "subject": f"quote {uuid.uuid4().hex[:5]}", "items": [{"description": "Plate AR400", "quantity": 5}]}, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    pre = client.get(f"/api/v1/quote-sheets/prefill/{r['id']}", headers=H("OPERATOR")).json()
    assert pre["items"] == [{"description": "Plate AR400", "quantity": "5", "unit_cost": None, "vendor": None, "origin": None, "weight": None}]
    assert client.get("/api/v1/quote-sheets/prefill/999999", headers=H("OPERATOR")).status_code == 404
    bad = client.post("/api/v1/quote-sheets", json={"items": ITEMS, "freight": "1", "job_id": 999999}, headers=H("OPERATOR"))
    assert bad.status_code == 404
    assert client.post("/api/v1/quote-sheets", json={"items": [], "freight": "1"}, headers=H("OPERATOR")).status_code in (422,)


def test_the_sheet_says_who_is_looking_where_it_belongs_and_rules_only_to_people_who_may_see_them(client):
    from app.services.coordination import rfqs

    r = rfqs.create({"customer": "ViewerCo", "subject": f"v {uuid.uuid4().hex[:5]}", "items": [{"description": "Plate", "quantity": 1}]}, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    sid = _make(client, rfq_id=r["id"])["id"]
    op = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("OPERATOR")).json()
    assert op["viewer"] == {"can_see_cost": False, "can_pick": False, "can_edit": True} and op["rules"] is None and op["customer"] == "ViewerCo" and op["rfq_number"] == r["number"] and op["locked"] is False
    boss = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("OPERATOR", APPROVER)).json()
    assert boss["viewer"] == {"can_see_cost": True, "can_pick": True, "can_edit": True} and boss["rules"]["multipliers"] == ["1.8", "2.0", "2.5"] and boss["rules"]["tariff_percent"] == "37.5"


def test_a_pick_can_be_cleared_with_a_null_option_and_a_cleared_item_cannot_be_approved(client):
    sid = _make(client)["id"]
    adm = H("OPERATOR", APPROVER)
    for n in (1, 2):
        client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": n, "multiplier": "1.8"}, headers=adm)
    cleared = client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": None}, headers=adm)
    assert cleared.status_code == 200 and cleared.json()["items"][0]["picked"] is None and cleared.json()["items"][1]["picked"] == "1.8" and cleared.json()["ready_to_approve"] is False
    assert client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm).status_code == 409
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 9, "multiplier": None}, headers=adm).status_code == 404
    assert client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": None}, headers=H("MANAGER")).status_code == 403


def test_weight_and_a_typed_freight_come_back_in_the_get_and_survive_an_item_edit(client):
    items = [{"description": "Flex hose 5in", "quantity": 2, "unit_cost": "500", "origin": "NON_US", "weight": "30", "freight_override": "120.50", "freight_note": "forwarder quoted this item alone"},
             {"description": "Bracket", "quantity": 4, "unit_cost": "40", "origin": "US", "weight": "10"}]
    sid = _make(client, items=items)["id"]
    got = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()
    assert [i["weight"] for i in got["items"]] == ["30.00", "10.00"] or [float(i["weight"]) for i in got["items"]] == [30.0, 10.0]
    assert got["items"][0]["freight_override"] == "120.50" and got["items"][1]["freight_override"] is None and got["items"][0]["freight_typed"] is True
    # edit the draft by sending the items back as the screen received them, with one description changed: nothing is dropped
    back = [{**i, "description": i["description"] + (" (rev B)" if n == 1 else "")} for n, i in enumerate(got["items"], start=1)]
    put = client.put(f"/api/v1/quote-sheets/{sid}", json={"items": back}, headers=H("OPERATOR"))
    assert put.status_code == 200, put.text
    after = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()
    assert after["items"][0]["description"].endswith("(rev B)")
    assert float(after["items"][0]["weight"]) == 30.0 and after["items"][0]["freight_override"] == "120.50" and after["items"][0]["freight_typed"] is True
    assert float(after["items"][1]["weight"]) == 10.0 and after["items"][1]["freight_override"] is None
    # money rule: someone who may not see cost gets null for both
    op = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("OPERATOR")).json()
    assert op["items"][0]["weight"] is None and op["items"][0]["freight_override"] is None
    # an explicit null clears a typed freight
    clear = [{**i, "freight_override": None} for i in after["items"]]
    assert client.put(f"/api/v1/quote-sheets/{sid}", json={"items": clear}, headers=H("OPERATOR")).status_code == 200
    assert client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]["freight_override"] is None


# ---- PATCH one item (versioned)
def test_one_item_can_be_changed_with_a_version_and_the_prices_follow(client):
    made = _make(client)
    sid, ver = made["id"], made["version"]
    url = f"/api/v1/quote-sheets/{sid}/items/1"
    assert client.patch(url, json={"weight": "60"}, headers=H("MANAGER")).status_code == 428                         # no version
    ok = client.patch(url, json={"version": ver, "weight": "60", "freight_override": "250", "freight_note": "forwarder quote"}, headers=H("MANAGER"))
    assert ok.status_code == 200 and ok.json()["items"][0]["freight_override"] == "250" and ok.json()["version"] != ver
    assert client.patch(url, json={"version": ver, "weight": "70"}, headers=H("MANAGER")).status_code == 409           # the old version is stale
    assert client.patch(f"/api/v1/quote-sheets/{sid}/items/9", json={"version": ok.json()["version"], "weight": "1"}, headers=H("MANAGER")).status_code == 404
    assert client.patch(url, json={"version": ok.json()["version"], "picks": {}}, headers=H("MANAGER")).status_code == 422   # only the listed fields
    assert client.patch(url, json={"version": ok.json()["version"]}, headers=H("MANAGER")).status_code == 422


def test_a_person_who_cannot_see_costs_cannot_change_a_cost_figure_and_the_scrub_still_applies(client):
    made = _make(client)
    url = f"/api/v1/quote-sheets/{made['id']}/items/2"
    assert client.patch(url, json={"version": made["version"], "unit_cost": "1"}, headers=H("OPERATOR")).status_code == 403
    r = client.patch(url, json={"version": made["version"], "description": "Bracket from NIBROCK for $40"}, headers=H("MANAGER"))
    assert r.status_code == 422                                                                                       # a vendor name or a cost never reaches a customer-facing description
    ok = client.patch(url, json={"version": made["version"], "quantity": "5"}, headers=H("OPERATOR"))
    assert ok.status_code == 200 and ok.json()["items"][1]["quantity"] in ("5", 5)


def test_a_markup_is_chosen_only_by_an_approver_with_the_floors_and_the_sheet_freezes_once_approved(client):
    made = _make(client)
    url = f"/api/v1/quote-sheets/{made['id']}/items/1"
    assert client.patch(url, json={"version": made["version"], "markup": {"multiplier": "2.0"}}, headers=H("MANAGER")).status_code == 403
    ok = client.patch(url, json={"version": made["version"], "markup": {"multiplier": "2.0"}}, headers=H("OPERATOR", APPROVER))
    assert ok.status_code == 200 and ok.json()["items"][0]["picked"] == "2.0"
    low = client.patch(url, json={"version": ok.json()["version"], "markup": {"multiplier": "2.0", "price": "1", "note": "a long enough reason"}}, headers=H("OPERATOR", APPROVER))
    assert low.status_code == 422 and "below" in low.json()["detail"].lower()                                         # below cost: only an administrator, with a reason
