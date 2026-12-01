"""Wave 4: per-plant reorder reminders. Temporary database; the equipment register is a fake; nothing is sent."""
import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services import reorder_reminders as rr
from tests.conftest import staff_token

USER = {"email": "w4r@alliedweldingsystems.com", "role": "OPERATOR"}


class _Eq:
    def __init__(self, tag, plant, days, cust="C1"):
        self.equipment_tag, self.plant_location, self.days_remaining, self.customer_id, self.customer_name = tag, plant, days, cust, "Reorder Co"
        self.component_name, self.suggested_replacement_sku, self.projected_replacement_date = f"liner {tag}", f"SKU-{tag}", "2026-12-15"
        self.estimated_wear_pct, self.alert_level, self.lifespan_basis, self.lifespan_basis_detail, self.last_service_order = 90.0, "WARNING_75_PCT", "OBSERVED", "avg of 3", "SO1"


class _Engine:
    def get_predictive_equipment(self, customer_id=None):
        return [_Eq("A", "Plant North", 10), _Eq("B", "Plant North", -3), _Eq("C", "Plant South", 400), _Eq("D", "Plant South", 30)]


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def test_reminders_group_by_plant_soonest_first_and_a_draft_has_no_price_and_is_not_sent():
    got = rr.due(45, engine=_Engine())
    assert [p["plant"] for p in got["plants"]] == ["Plant North", "Plant South"] and got["total_parts"] == 3
    assert [x["equipment_tag"] for x in got["plants"][0]["parts"]] == ["B", "A"] and got["plants"][0]["soonest_days"] == -3
    d = rr.draft("C1", "Plant North", "buyer@customer-example.test", USER, engine=_Engine())
    assert d["drafted"] and d["parts"] == 2
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, d["action_id"])
        assert row.status == "PENDING" and "$" not in row.args["body"] and "Plant North" in row.args["subject"]
    with pytest.raises(ValueError):
        rr.draft("C1", "Plant North", "not an email", USER, engine=_Engine())
    with pytest.raises(LookupError):
        rr.draft("C1", "Nowhere", "buyer@customer-example.test", USER, engine=_Engine())


def test_the_routes_answer_even_with_no_register(client):
    h = {"Authorization": "Bearer " + staff_token("w4r-op@alliedweldingsystems.com", "OPERATOR")}
    assert client.get("/api/v1/reorder-reminders/due", headers=h).status_code == 200
    assert client.post("/api/v1/reorder-reminders/draft", json={"customer_id": "X", "plant": "Y", "to": "a@b.test"}, headers=h).status_code in (404, 422)
    assert client.get("/api/v1/reorder-reminders/due").status_code in (401, 403)


def test_a_manager_can_send_a_test_alert_to_a_named_staff_account_only(client, monkeypatch):
    import uuid

    from app.models.db_models import StaffContactDB
    from app.services.coordination import notify

    tag = uuid.uuid4().hex[:6]
    on, off = f"w4on-{tag}@alliedweldingsystems.com", f"w4off-{tag}@alliedweldingsystems.com"
    with SessionLocal() as db:
        db.add(StaffContactDB(email=on, name="On Person", channels=["email"], active=True))
        db.add(StaffContactDB(email=off, name="Off Person", channels=["email"], active=False))
        db.commit()
    notify.forget_contacts()
    seen = []
    monkeypatch.setattr(notify, "notify", lambda *a, **k: seen.append((a, k)) or None)      # nothing is delivered in a test
    op = {"Authorization": "Bearer " + staff_token("w4t-op@alliedweldingsystems.com", "OPERATOR")}
    mg = {"Authorization": "Bearer " + staff_token("w4t-mg@alliedweldingsystems.com", "MANAGER")}
    assert client.post("/api/v1/alerts/test-for", json={"email": on}, headers=op).status_code == 403
    assert client.post("/api/v1/alerts/test-for", json={"email": f"nobody-{tag}@x.test"}, headers=mg).status_code == 404
    assert client.post("/api/v1/alerts/test-for", json={"email": off}, headers=mg).status_code == 409
    ok = client.post("/api/v1/alerts/test-for", json={"email": on}, headers=mg)
    assert ok.status_code == 200 and ok.json()["to"] == on and len(seen) == 1 and seen[0][1]["to"] == [on]
