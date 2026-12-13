"""editable / locked_reason / actions on list rows, by role. Temporary database; reading only."""
import uuid

from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, _job


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"rr-{role.lower()}@alliedweldingsystems.com", role)}


def test_rfq_rows_say_whether_this_person_may_edit_and_why_not(client, auth_enforced):
    r, j = _job()
    out = client.get("/api/v1/rfqs?open_only=false", headers=H("OPERATOR")).json()
    mine = [x for x in out["rfqs"] if x["number"] == r["number"]][0]
    assert mine["editable"] is True and mine["locked_reason"] is None
    labels = [a["label"] for a in mine["actions"]]
    assert "Open the job" in labels or "Make the job" in labels
    assert all({"label", "method", "path"} <= set(a) for a in mine["actions"])
    v = client.get("/api/v1/rfqs?open_only=false", headers=H("VIEWER")).json()
    vm = [x for x in v["rfqs"] if x["number"] == r["number"]][0]
    assert vm["editable"] is False and "only staff" in vm["locked_reason"] and not any(a["method"] == "PATCH" for a in vm["actions"])


def test_a_closed_request_is_locked_with_its_reason(client, auth_enforced):
    from app.services.coordination import rfqs

    r, _ = _job()
    rfqs.update(r["id"], {"status": "LOST", "reason": "price"}, BOSS)
    row = [x for x in client.get("/api/v1/rfqs?open_only=false", headers=H("MANAGER")).json()["rfqs"] if x["number"] == r["number"]][0]
    assert row["editable"] is False and "closed" in row["locked_reason"]


def test_vendors_shipments_orders_leads_and_records_carry_the_fields(client, auth_enforced):
    for path, key in (("/api/v1/vendors", "jobs"), ("/api/v1/shipments", "shipments")):
        body = client.get(path, headers=H("OPERATOR")).json()
        for row in body.get(key, [])[:5]:
            assert row["editable"] is True and "actions" in row
        body = client.get(path, headers=H("VIEWER")).json()
        for row in body.get(key, [])[:5]:
            assert row["editable"] is False and row["locked_reason"]
    orders = client.get("/api/v1/orders", headers=H("MANAGER")).json()["items"]
    assert all(o["editable"] is True and o["locked_reason"] is None for o in orders[:5])                     # staff: the internal notes can be typed over
    vorders = client.get("/api/v1/orders", headers=H("VIEWER")).json()["items"]
    assert all(o["editable"] is False and o["locked_reason"] for o in vorders[:5])
    leads = client.get("/api/v1/leads", headers=H("OPERATOR")).json()["items"]
    assert all(l["editable"] is True for l in leads[:5])
    recs = client.get("/api/v1/contacts?kind=customer", headers=H("OPERATOR")).json()["items"]
    assert recs and all(r["editable"] is True and r["id"].startswith("customer:") and any(a["path"].startswith("/api/v1/records/customer/") for a in r["actions"]) for r in recs[:5])
    carriers = client.get("/api/v1/contacts?kind=carrier", headers=H("OPERATOR")).json()["items"]
    assert all(c["editable"] is False and "Carriers" in c["locked_reason"] for c in carriers[:5])
    accts = client.get("/api/v1/accounts?kind=customer", headers=H("VIEWER"))
    assert accts.status_code == 403
