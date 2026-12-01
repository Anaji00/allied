"""An old quote counts as chased only when the follow-up email was really sent, not when the draft was made. Temporary database; nothing is sent."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, RfqDB
from app.services.coordination import rfqs
from tests.conftest import staff_token

BOSS = {"email": "boss.chase@alliedweldingsystems.com", "role": "MANAGER"}


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"chase-{role.lower()}@alliedweldingsystems.com", role)}


def _quote(days_old=60):
    r = rfqs.create({"customer": "Quiet Chase Co", "subject": f"quote {uuid.uuid4().hex[:5]}", "contact_email": "buyer@quiet-chase.test", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    with SessionLocal() as db:
        row = db.get(RfqDB, r["id"])
        row.status, row.quoted_at, row.quote_number = "QUOTE_SENT", datetime.now(timezone.utc) - timedelta(days=days_old), f"Q{uuid.uuid4().hex[:4]}"
        db.commit()
    return r["id"]


def _shown(client, qid):
    items = client.get("/api/v1/quotes/open", params={"older_than_days": 30, "include_kept": True}, headers=H()).json()["items"]
    return next(i for i in items if i["id"] == qid)


def _set_status(action_id, status, sent="SENT"):
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, action_id)
        a.status, a.decided_at = status, datetime.now(timezone.utc)
        a.result = {"done": "Email handled", "status": sent} if status == "DONE" else a.result
        db.commit()


def test_a_chase_draft_is_not_a_chase_until_it_is_sent(client):
    qid = _quote()
    r = client.post(f"/api/v1/quotes/{qid}/chase", json={"note": "Any questions?"}, headers=H())
    assert r.status_code == 200 and r.json()["outcome"] == "CHASE_DRAFTED"
    shown = _shown(client, qid)
    assert shown["outcome"] == "CHASE_DRAFTED" and shown["last_follow_up_at"] is None       # a draft waiting for approval
    _set_status(r.json()["action_id"], "DONE")
    shown = _shown(client, qid)
    assert shown["outcome"] == "CHASED" and shown["last_follow_up_at"]                      # the email went out


def test_a_draft_that_was_only_drafted_because_sending_is_off_is_not_a_chase(client):
    qid = _quote()
    r = client.post(f"/api/v1/quotes/{qid}/chase", json={}, headers=H())
    _set_status(r.json()["action_id"], "DONE", sent="DRAFTED")                              # the tool finished, but nothing left the building
    shown = _shown(client, qid)
    assert shown["outcome"] == "CHASE_DRAFTED" and shown["last_follow_up_at"] is None


@pytest.mark.parametrize("status", ["CANCELLED", "FAILED", "EXPIRED"])
def test_a_chase_draft_that_never_went_out_leaves_the_quote_unchased(client, status):
    qid = _quote()
    r = client.post(f"/api/v1/quotes/{qid}/chase", json={}, headers=H())
    _set_status(r.json()["action_id"], status)
    shown = _shown(client, qid)
    assert shown["outcome"] is None and shown["last_follow_up_at"] is None


def test_listing_the_quotes_writes_nothing(client):
    qid = _quote()
    r = client.post(f"/api/v1/quotes/{qid}/chase", json={}, headers=H())
    _set_status(r.json()["action_id"], "DONE")
    _shown(client, qid)
    with SessionLocal() as db:
        row = db.get(RfqDB, qid)
        assert row.followup_outcome == "CHASE_DRAFTED" and row.last_follow_up_at is None      # reading did not change the row
