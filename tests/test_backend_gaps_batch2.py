"""Gap list, batch 2: open vendor questions (GET /follow-ups/vendor-asks) and the masking preview (POST /ai/mask-preview). Temporary database; nothing is sent; no AI is called."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.container import get_entity_matcher
from app.core.database import SessionLocal
from app.models.db_models import NotificationDB, VendorJobDB
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"gap2-{role.lower()}@alliedweldingsystems.com", role)}


def _vendor_job(tag):
    with SessionLocal() as db:
        j = VendorJobDB(vendor=f"Zibo Works {tag}", description="liner plates", po_number=f"P{tag}")
        db.add(j)
        db.commit()
        return j.id


def _alert(job_id, words, key_extra="e1", ack=False):
    from datetime import datetime, timezone

    with SessionLocal() as db:
        db.add(NotificationDB(dedup_key=f"vendor-reply:{job_id}:{key_extra}", kind="alert", title="Zibo replied about PO", body=f"Summary.\n\nNo clear ship date, so nothing was changed.\n\n\"{words}\"",
                              recipients=[], acknowledged_at=datetime.now(timezone.utc) if ack else None))
        db.commit()


def test_open_vendor_questions_list_only_unanswered_needs_info_with_the_job_id(client):
    tag = uuid.uuid4().hex[:5]
    asking, dated, done, unmatched = _vendor_job(tag), _vendor_job(tag + "b"), _vendor_job(tag + "c"), _vendor_job(tag + "d")
    _alert(asking, "Hello. Which finish do you want on the plates? Please confirm so we can start.")
    _alert(dated, "We will ship on 12 Nov from the port.")                       # a date, not a question: not listed
    _alert(done, "Can you confirm the drawing revision?", ack=True)             # already handled
    with SessionLocal() as db:
        db.add(NotificationDB(dedup_key=f"vendor-reply:unmatched:{unmatched}", kind="alert", title="x", body='"Can you confirm?"', recipients=[]))
        db.commit()
    got = client.get("/api/v1/follow-ups/vendor-asks", headers=H()).json()
    ids = {r["vendor_job_id"] for r in got["items"]}
    assert asking in ids and dated not in ids and done not in ids and unmatched not in ids
    row = next(r for r in got["items"] if r["vendor_job_id"] == asking)
    assert row["vendor"].startswith("Zibo Works") and row["po_number"] == f"P{tag}" and row["question"] == "Which finish do you want on the plates?" and row["question_needs_rewording"] is False
    assert "vendor-reply-draft" in row["next_step"]
    assert client.get("/api/v1/follow-ups/vendor-asks").status_code in (401, 403) and client.get("/api/v1/follow-ups/vendor-asks", headers=H("VIEWER")).status_code == 403


def test_a_question_with_figures_is_left_for_the_person_to_reword(client):
    tag = uuid.uuid4().hex[:5]
    j = _vendor_job(tag)
    _alert(j, "Can you confirm the price of 4500 dollars for PO 123456?")
    row = next(r for r in client.get("/api/v1/follow-ups/vendor-asks", headers=H()).json()["items"] if r["vendor_job_id"] == j)
    assert row["question"] is None and row["question_needs_rewording"] is True


CUSTOMER = "Owens Corning"
SECRETS = [CUSTOMER, "buyer@oc-example.test", "555-123-4567", "$48,920.00", "4500123456", "Nibrock"]


def test_the_mask_preview_returns_the_masked_text_and_counts_but_never_an_original(client, monkeypatch):
    monkeypatch.setitem(get_entity_matcher().customers_cache, "C-MASK1", {"customer_name": CUSTOMER, "email": "", "phone": ""})
    monkeypatch.setitem(get_entity_matcher().vendors_cache, "V-MASK1", {"vendor_name": "Nibrock", "email": "", "phone": ""})
    text = f"Please tell {CUSTOMER} that Nibrock will ship PO 4500123456 for $48,920.00. Write to buyer@oc-example.test or call 555-123-4567."
    r = client.post("/api/v1/ai/mask-preview", json={"text": text}, headers=H())
    assert r.status_code == 200
    out = r.json()
    for secret in SECRETS:
        assert secret.lower() not in r.text.lower(), secret
    assert out["placeholder_total"] >= 4 and out["placeholders"].get("CUSTOMER") == 1 and out["placeholders"].get("EMAIL") == 1
    assert "[CUSTOMER_1_" in out["masked_text"] and isinstance(out["would_be_sent"], bool) and out["refused"] == [] and out["would_be_sent"] is True


def test_the_job_option_also_hides_that_jobs_customer_and_bad_input_is_refused(client):
    from app.services.coordination import jobs, rfqs

    tag = uuid.uuid4().hex[:5]
    boss = {"email": f"boss.{tag}@alliedweldingsystems.com", "role": "MANAGER"}
    name = f"Obscure Foundry {tag}"
    r = rfqs.create({"customer": name, "subject": "liners", "contact_email": f"b@obscure-{tag}.test"}, boss, announce=False)
    j = jobs.from_rfq(r["id"], boss)
    text = f"Quote for {name} please."
    plain = client.post("/api/v1/ai/mask-preview", json={"text": text}, headers=H()).json()
    withjob = client.post("/api/v1/ai/mask-preview", json={"text": text, "job": j["ref"]}, headers=H())
    assert name.lower() not in withjob.text.lower() and "[CUSTOMER_" in withjob.json()["masked_text"]
    assert plain["masked_text"] != "" and client.post("/api/v1/ai/mask-preview", json={"text": text, "job": "JOB-NOPE"}, headers=H()).status_code == 404
    assert client.post("/api/v1/ai/mask-preview", json={"text": ""}, headers=H()).status_code == 422
    assert client.post("/api/v1/ai/mask-preview", json={"text": "x" * 20001}, headers=H()).status_code == 422
    assert client.post("/api/v1/ai/mask-preview", json={"text": text}).status_code in (401, 403)
    assert client.post("/api/v1/ai/mask-preview", json={"text": text}, headers=H("VIEWER")).status_code == 403


# ----------------------------------------------------------------------------------------------- item 4: the app's own columns beside board rows (read only, never written to monday)

def _board(role, items):
    from app.services.coordination import boards

    bid = str(uuid.uuid4().int % 10**9)
    with boards._lock:
        boards._mirror[bid] = {"board_id": bid, "name": f"{role} board", "role": role, "read_at": "now", "groups": [], "columns": [{"id": "status", "title": "Status", "type": "status"}], "items": items}
    return bid


def test_rfq_rows_carry_the_apps_last_follow_up_date(monkeypatch):
    from datetime import datetime, timezone

    from app.models.db_models import RfqDB
    from app.services.coordination import boards, rfqs

    tag = uuid.uuid4().hex[:5]
    boss = {"email": f"boss.g2.{tag}@alliedweldingsystems.com", "role": "MANAGER"}
    r = rfqs.create({"customer": f"Cust {tag}", "subject": "liners", "contact_email": f"c@x-{tag}.test"}, boss, announce=False)
    item = f"9{uuid.uuid4().int % 10**7}"
    with SessionLocal() as db:
        db.query(RfqDB).filter(RfqDB.id == r["id"]).update({"monday_item_id": item, "last_follow_up_at": datetime(2026, 11, 16, 15, tzinfo=timezone.utc)})
        db.commit()
    bid = _board("rfqs", [{"id": item, "name": "D cone liner", "values": {"status": "Stuck"}}])
    v = boards.view(bid)
    assert v["app_columns"] == [{"key": "last_follow_up_at", "title": "Last follow up"}]
    assert v["items"][0]["app"]["last_follow_up_at"].startswith("2026-11-16")


def test_vendor_rows_carry_po_received_lead_start_eta_and_gate_dates():
    from datetime import datetime, timezone

    from app.models.db_models import EngineerGateDB, JobDB, PurchaseOrderDB
    from app.services.coordination import boards

    tag = uuid.uuid4().hex[:5]
    item = f"8{uuid.uuid4().int % 10**7}"
    with SessionLocal() as db:
        job = JobDB(ref=f"JOB-G2-{tag}", title="t", customer=f"Cust {tag}")
        db.add(job)
        db.flush()
        po = PurchaseOrderDB(job_id=job.id, vendor=f"Vend {tag}", status="SENT", lines=[])
        db.add(po)
        db.flush()
        db.add(VendorJobDB(vendor=f"Vend {tag}", description="plates", po_number=f"P{tag}", monday_item_id=item, purchase_order_id=po.id, po_received_on="2026-11-02", lead_start_on="2026-11-05", eta_on="2026-12-20"))
        db.add(EngineerGateDB(job_id=job.id, po_id=po.id, gate=1, status="APPROVED", decided_at=datetime(2026, 11, 10, 15, tzinfo=timezone.utc)))
        db.add(EngineerGateDB(job_id=job.id, po_id=po.id, gate=2, status="REJECTED", decided_at=datetime(2026, 11, 12, 15, tzinfo=timezone.utc)))
        db.commit()
    bid = _board("vendors", [{"id": item, "name": "Plates", "values": {"status": "FABRICATION"}}])
    v = boards.view(bid)
    a = v["items"][0]["app"]
    assert a["po_received_on"] == "2026-11-02" and a["lead_start_on"] == "2026-11-05" and a["eta_on"] == "2026-12-20"
    assert a["gate1_on"] == "2026-11-10" and a["gate2_on"] is None                    # a rejected gate has no date
    assert {c["key"] for c in v["app_columns"]} == {"po_received_on", "lead_start_on", "eta_on", "gate1_on", "gate2_on"}


def test_engineering_rows_get_the_customer_only_from_a_linked_job_and_never_a_guess(monkeypatch):
    from app.models.db_models import JobDB
    from app.services.coordination import boards

    tag = uuid.uuid4().hex[:5]
    linked, unlinked = f"7{uuid.uuid4().int % 10**7}", f"6{uuid.uuid4().int % 10**7}"
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-E2-{tag}", title="drawing", customer=f"Linked Customer {tag}", monday_item_id=linked))
        db.commit()
    from app.services.coordination import projects

    fake = {"projects": [{"milestones": [{"item_id": linked, "state": "OPEN", "days": 3, "owner_emails": []}, {"item_id": unlinked, "state": "OPEN", "days": 5, "owner_emails": []}]}]}
    monkeypatch.setattr(projects, "overview", lambda *a, **k: fake)
    bid = _board("projects", [{"id": linked, "name": "Liner", "values": {"status": "Scanned"}}, {"id": unlinked, "name": "Other", "values": {"status": "Scanned"}}])
    rows = {r["id"]: r for r in boards.view(bid)["items"]}
    assert rows[linked]["app"]["customer"] == f"Linked Customer {tag}" and rows[unlinked]["app"]["customer"] is None
    assert "scan_date" not in rows[linked]["app"]
