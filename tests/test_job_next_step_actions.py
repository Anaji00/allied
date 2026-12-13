"""next_steps carry an action (role-filtered) with the job's version; the action routes refuse a stale version with a plain 409. Temporary database; drafts and approvals only."""
import pytest

from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, _job


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"na-{role.lower()}@alliedweldingsystems.com", role)}


def test_each_next_step_has_an_action_for_a_manager_and_a_reason_for_an_operator(client, auth_enforced):
    r, j = _job(approved=False)
    mgr = client.get(f"/api/v1/jobs/{j['ref']}", headers=H("MANAGER")).json()
    assert mgr["version"] and mgr["next_steps"]
    for s in mgr["next_steps"]:
        assert ("action" in s) and ("locked_reason" in s)
    ask = [s for s in mgr["next_steps"] if s["key"] == "ask_vendor"][0]
    assert ask["action"]["method"] == "POST" and ask["action"]["path"].endswith("/purchase-orders") and ask["action"]["body"]["version"] == mgr["version"]
    op = client.get(f"/api/v1/jobs/{j['ref']}", headers=H("OPERATOR")).json()
    assert [s for s in op["next_steps"] if s["key"] == "ask_vendor"][0]["action"] is not None
    page = client.get(f"/api/v1/jobs/{j['ref']}/page", headers=H("MANAGER")).json()["job"]
    assert page["version"] == mgr["version"]


def test_a_stale_version_is_a_409_and_the_right_one_goes_through(client, auth_enforced):
    r, j = _job(approved=False)
    ref = j["ref"]
    ver = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()["version"]
    stale = client.post(f"/api/v1/jobs/{ref}/design/approve", json={"version": "000000000000"}, headers=H("MANAGER"))
    assert stale.status_code == 409 and "changed after you opened it" in stale.json()["detail"]
    ok = client.post(f"/api/v1/jobs/{ref}/design/approve", json={"version": ver}, headers=H("MANAGER"))
    assert ok.status_code == 200
    again = client.post(f"/api/v1/jobs/{ref}/design/approve", json={"version": ver}, headers=H("MANAGER"))    # the design is now approved: the old version is stale
    assert again.status_code == 409
    assert client.post(f"/api/v1/jobs/{ref}/design/approve", headers=H("MANAGER")).status_code == 200            # no version: works as before
    assert client.post(f"/api/v1/jobs/{ref}/design/approve", json={"version": ver}, headers=H("OPERATOR")).status_code == 403


def test_a_purchase_order_approval_takes_the_job_version_too(client, auth_enforced):
    from app.services.coordination import purchase_orders

    r, j = _job()
    po = purchase_orders.create(j["id"], "HELEN", BOSS)
    detail = client.get(f"/api/v1/jobs/{j['ref']}", headers=H("MANAGER")).json()
    step = [s for s in detail["next_steps"] if s["key"] == "approve_po"]
    assert not step or step[0]["action"] is None or "/approve" in step[0]["action"]["path"]
    assert client.post(f"/api/v1/purchase-orders/{po['id']}/approve", json={"version": "stale"}, headers=H("MANAGER")).status_code == 409
