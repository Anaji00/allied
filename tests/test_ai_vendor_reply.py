"""A reply to a vendor is written from the dates on record, never with a price, and waits as a draft. The kinds of vendor message are sorted by plain rules when no AI is on.
Temporary database; nothing is sent."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, VendorJobDB
from app.services import ai_vendor_reply as vr
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"vr-{role.lower()}@alliedweldingsystems.com", role)}


def _job(vendor="Nibrock, Inc.", po="9282", promised="2026-11-24", original="2026-11-04"):
    with SessionLocal() as db:
        j = VendorJobDB(vendor=vendor, description="wear plate", po_number=po, promised_on=promised, promised_original=original, status="IN PRODUCTION")
        db.add(j)
        db.commit()
        return j.id


@pytest.mark.parametrize("text,kind", [
    ("Please find our proforma invoice attached for the deposit.", "proforma"),
    ("Photos of the finished plates are attached.", "photos"),
    ("Your order has shipped out today.", "shipped"),
    ("Sorry, we are delayed, waiting for material.", "slipping"),
    ("Please confirm the drawing revision.", "needs_info"),
    ("We will ship on Nov 24.", "new_date"),
    ("Thanks.", "other"),
    ("", "other"),
])
def test_plain_rules_sort_a_vendor_message(text, kind):
    assert vr.classify(text) == kind


def test_a_new_date_reply_uses_only_the_dates_on_record_and_no_price_or_customer():
    mail = vr.compose("slipping", {"po_number": "9282", "promised_on": "2026-11-24", "promised_original": "2026-11-04"})
    assert "Nov 4, 2026" in mail["body"] and "Nov 24, 2026" in mail["body"] and "PO 9282" in mail["body"]
    assert "$" not in mail["body"] and "customer" not in mail["body"].lower()
    missing = vr.compose("new_date", {"po_number": "9282"})
    assert "[TO CONFIRM: the date]" in missing["body"]                                         # a missing fact is left for a person


def test_a_needs_info_reply_quotes_the_question_and_leaves_the_answer_to_a_person():
    mail = vr.compose("needs_info", {"po_number": "9282"}, "Which revision of the drawing is approved?")
    assert "Which revision" in mail["body"] and "[TO CONFIRM: our answer]" in mail["body"]


def test_the_route_stages_a_draft_and_sends_nothing(client):
    jid = _job()
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "reply_text": "We are delayed by a week."}, headers=H())
    assert r.status_code == 200 and r.json()["drafted"] and r.json()["kind"] == "slipping"
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, r.json()["action_id"])
        assert a.status == "PENDING" and a.args["_audience"] == "vendor" and "$" not in a.args["body"]
        assert "Nov 24, 2026" in a.args["body"]


def test_unknown_order_unknown_kind_and_missing_address_are_plain_errors(client):
    assert client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": 99999999}, headers=H()).status_code == 404
    assert client.post("/api/v1/ai/vendor-reply-draft", json={}, headers=H()).status_code == 422
    jid = _job()
    assert client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "bribe"}, headers=H()).status_code == 422
    nov = _job(vendor="Nobody Known Ltd")
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": nov, "kind": "new_date"}, headers=H())
    assert r.status_code == 200 and r.json()["needs_address"] is True and r.json()["drafted"] is False      # a missing address is a flag the screen answers with an address box, not an error


@pytest.mark.parametrize("question", ["What about the $48,000 on SO 12889?", "37.5% margin ok on 1,234.56 USD?", "Customer PO 45009 total 12k", "send to a@b.com", "is it Net 30?"])
def test_a_question_with_figures_is_refused_not_sent_to_the_vendor(client, question):
    jid = _job()
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "needs_info", "question": question}, headers=H())
    assert r.status_code == 422 and "Leave those out" in r.json()["detail"]
    assert client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "needs_info", "question": "Which drawing revision is approved?"}, headers=H()).status_code == 200


def test_the_guard_refusing_a_draft_is_a_plain_422_not_a_500(client, monkeypatch):
    from app.services.assistant import agent

    def refuse(*a, **k):
        raise ValueError("This email to a vendor names the customer. Take the name out.")

    monkeypatch.setattr(agent, "_propose", refuse)
    jid = _job(po="9283")                                                                  # its own PO number: an earlier test's waiting draft for PO 9282 is not this order's
    r = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "photos"}, headers=H())
    assert r.status_code == 422 and "names the customer" in r.json()["detail"]


def test_a_huge_reply_paste_is_read_only_as_far_as_the_cap_and_the_pattern_is_bounded():
    import time

    start = time.time()
    assert vr.classify("which " * 200000) == "other"
    assert time.time() - start < 2.0
    assert vr.classify(("x" * 6000) + " proforma invoice") == "other"                    # beyond 5,000 characters is not read


def test_a_viewer_cannot_draft(client):
    jid = _job()
    assert client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "photos"}, headers=H("VIEWER")).status_code == 403


def test_a_close_vendor_name_in_the_list_comes_back_as_a_one_call_action(client, monkeypatch):
    from app.services import master_vendors

    monkeypatch.setattr(master_vendors, "suggest", lambda name, limit=5: [{"vendor_id": "V-9", "vendor_name": "Nibrock, Inc.", "email": "dparker@nibrock-inc.test", "reason": "same first word"}])
    jid = _job(vendor="Zzqx Fabrication Unlisted", po="9284")
    got = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": jid, "kind": "new_date"}, headers=H()).json()
    assert got["needs_address"] is True
    use = got["use_actions"][0]
    assert use["label"] == "Use dparker@nibrock-inc.test (Nibrock, Inc.)" and use["method"] == "POST" and use["body"]["use_vendor_id"] == "V-9"
    done = client.post(use["path"], json=use["body"], headers=H()).json()
    assert done["drafted"] is True and "dparker@nibrock-inc.test" in str(done["to"])
    bad = client.post("/api/v1/ai/vendor-reply-draft", json={"vendor_job_id": _job(vendor="Zzqx Fabrication Unlisted", po="9285"), "kind": "new_date", "use_vendor_id": "V-other"}, headers=H())
    assert bad.status_code == 422
