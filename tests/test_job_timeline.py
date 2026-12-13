"""GET /jobs/{ref}/timeline: one merged newest-first list of changes, comments, files and mail for a job, role-filtered, no money below manager. Temp DB only."""
import uuid
from datetime import datetime, timezone

from app.core.database import SessionLocal
from app.models.db_models import MailLogDB
from app.services.coordination import updates
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, _job


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"tl-{role.lower()}@alliedweldingsystems.com", role)}


def test_the_timeline_merges_comments_mail_and_changes_newest_first_and_hides_money_from_operators(client, auth_enforced):
    r, j = _job()
    ref = j["ref"]
    updates.post("rfq", r["number"], "Customer agreed to pay $48,250.00 for the lot, please proceed.", BOSS)
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender="cust@example.test", subject=f"Re: {r['number']} quote", direction="in", category="rfq", outcome="LOGGED_ONLY",
                         needs_action=False, summary="Total is $9,999.00 as agreed", received_at=datetime.now(timezone.utc)))
        db.commit()
    mgr = client.get(f"/api/v1/jobs/{ref}/timeline", headers=H("MANAGER"))
    assert mgr.status_code == 200
    out = mgr.json()
    kinds = {e["kind"] for e in out["events"]}
    assert {"change", "comment", "mail"} <= kinds and out["staff"] is True
    ats = [e["at"] for e in out["events"]]
    assert ats == sorted(ats, reverse=True)                                              # newest first
    assert "$48,250.00" in str(out) and "$9,999.00" in str(out)
    op = client.get(f"/api/v1/jobs/{ref}/timeline", headers=H("OPERATOR")).json()
    assert {"comment", "mail"} <= {e["kind"] for e in op["events"]}
    assert "48,250" not in str(op) and "9,999" not in str(op)                            # no money for an operator
    assert all({"at", "kind", "sentence"} <= set(e) for e in op["events"])


def test_a_viewer_sees_only_the_jobs_own_milestones_and_an_unknown_job_is_a_404(client, auth_enforced):
    r, j = _job()
    updates.post("rfq", r["number"], "Internal: margin is thin on this one.", BOSS)
    v = client.get(f"/api/v1/jobs/{j['ref']}/timeline", headers=H("VIEWER"))
    assert v.status_code == 200 and v.json()["staff"] is False
    assert {e["kind"] for e in v.json()["events"]} <= {"change"} and "margin" not in str(v.json())
    assert client.get("/api/v1/jobs/JOB-NOPE-0000/timeline", headers=H("OPERATOR")).status_code == 404
    assert client.get(f"/api/v1/jobs/{j['ref']}/timeline").status_code in (401, 403)
    assert len(client.get(f"/api/v1/jobs/{j['ref']}/timeline?limit=1", headers=H("MANAGER")).json()["events"]) == 1
