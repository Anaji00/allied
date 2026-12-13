"""CEO click-count findings: queued drafts show on the job, system notes are marked, Today has no repeats and says when it is still checking, internal stock is not a vendor. Temp DB only."""
import time
import uuid

from app.config import settings
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def H(email, role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def _job(email="clk-q@clk-co.test"):
    from app.services.coordination import jobs, rfqs

    r = rfqs.create({"customer": "Clk Co", "subject": f"clk {uuid.uuid4().hex[:5]}", "contact_email": email, "items": [{"description": "liner", "quantity": 2}]}, OP, announce=False)
    return r, jobs.from_rfq(r["id"], OP)


def test_take_and_reply_draft_shows_in_the_jobs_waiting_and_drafts(client, auth_enforced):
    r, j = _job()
    out = client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H(OP["email"])).json()
    assert out["drafted"] is True
    page = client.get(f"/api/v1/jobs/{j['ref']}", headers=H(OP["email"])).json()
    assert any(d["id"] == out["action_id"] and d["status"] == "PENDING" for d in page["drafts"])
    assert any(w.get("action_id") == out["action_id"] for w in page["waiting"])


def test_the_auto_note_is_a_system_line_not_a_person(client, auth_enforced):
    from app.services.coordination import updates

    r, _j = _job("clk-n@clk-co.test")
    client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H(OP["email"]))
    notes = [c for c in updates.thread("rfq", r["number"], OP["email"], include_notes=False) if "waiting for approval" in c["body"]]
    assert notes and all(n["system"] is True and n["kind"] == "system" and n["author_name"] == "Allied system" and n["author_email"] == updates.SYSTEM_EMAIL for n in notes)
    person = updates.post("rfq", r["number"], "A real comment", OP)
    assert person["system"] is False and person.get("kind", "comment") == "comment"


def test_today_never_lists_the_same_row_twice():
    from app.services import my_day

    a = {"id": "rfq:5", "kind": "rfq", "severity": "normal", "age_days": 2, "link": "/orders?kind=rfq&ref=RFQ-5"}
    b = {**a, "severity": "high", "age_days": 1}
    f = {"id": "follow:rfq:RFQ-5", "kind": "follow", "severity": "low", "age_days": 0, "link": "/orders?kind=rfq&ref=RFQ-5"}
    other = {"id": "job:J1", "kind": "job", "severity": "low", "age_days": 0, "link": "/jobs/J1"}
    out = my_day._dedupe([a, b, f, other])
    assert [r["id"] for r in out] == ["rfq:5", "job:J1"] and out[0]["severity"] == "high"


def test_today_says_scanning_while_a_rebuild_is_under_way(monkeypatch):
    from app.services import today_cache

    monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", 20)
    monkeypatch.setattr(settings, "TODAY_FIRST_BUILD_SECONDS", 0.01)
    user = {"email": f"scan-{uuid.uuid4().hex[:5]}@alliedweldingsystems.com", "role": "MANAGER"}

    def slow():
        time.sleep(0.4)
        return {"total": 1, "items": [{"id": "x"}]}

    first = today_cache.serve("my_day", user, slow, {"total": 0, "items": []})
    assert first["scanning"] is True and first["loading"] is True and first["as_of"] is None and first["items"] == []
    time.sleep(0.8)
    second = today_cache.serve("my_day", user, slow, {"total": 0, "items": []})
    assert second["scanning"] is False and second["as_of"] and second["total"] == 1
    third = today_cache.serve("my_day", user, slow, {"total": 0, "items": []}, refresh=True)
    assert third["total"] in (0, 1) and "scanning" in third


def test_internal_stock_is_not_a_vendor_to_ask_for_a_price():
    from app.services import contacts, master_vendors, vendor_price_request

    assert master_vendors.is_internal("Allied Internal Stock / Shop Services") and master_vendors.is_internal("STOCK")
    assert not master_vendors.is_internal("Nibrock, Inc.")
    assert not any("allied internal" in (v["name"] or "").lower() for v in contacts._vendors())
    assert not any(s["vendor_id"] == "STOCK" for s in master_vendors.suggest("Allied Internal Stock"))


def test_a_pending_draft_is_a_separate_waiting_line_not_stage_text(client, auth_enforced):
    r, j = _job("clk-w@clk-co.test")
    out = client.post(f"/api/v1/rfqs/{r['number']}/take-and-reply", headers=H(OP["email"])).json()
    assert out["drafted"] is True
    page = client.get(f"/api/v1/jobs/{j['ref']}", headers=H(OP["email"])).json()
    stages = page.get("stages") or page.get("stage_list") or page.get("timeline") or []
    text = " ".join(str(s.get("blocked_reason") or "") for s in stages)
    assert "draft is waiting" not in text.lower() and "Send email" not in text
    line = page["waiting_line"]
    assert line and line.startswith("Waiting on ") and out["subject"][:20] in line or "waiting" in line.lower()
