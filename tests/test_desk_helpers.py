"""Brief, snippets, bulk, quiet customers, hand-offs. Temp DB; every outbound thing is a draft; nothing is sent."""
import uuid
from datetime import timedelta

from app.core.database import SessionLocal
from app.models.db_models import MailTemplateDB, RfqDB
from app.services import mail_reply
from app.services.coordination import rfqs, workdays
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def H(email, role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(email, role)}


def _rfq(customer="Desk Co", email="q@desk-co.test"):
    return rfqs.create({"customer": customer, "subject": f"desk {uuid.uuid4().hex[:6]}", "contact_email": email, "items": [{"description": "Plate", "quantity": 2}]}, BOSS, announce=False)


def test_brief_is_role_aware_and_money_free_for_operators(client, auth_enforced):
    _rfq()
    mgr = client.get("/api/v1/today/brief", headers=H(BOSS["email"], "MANAGER")).json()
    op = client.get("/api/v1/today/brief", headers=H(OP["email"])).json()
    assert mgr["view"] == "manager" and op["view"] == "operator" and mgr["count"] <= 5 and op["count"] <= 5
    assert all("$" not in c["text"] for c in op["cards"]) and not op["money_shown"]
    assert any(c["key"] == "new_requests" for c in mgr["cards"])
    assert client.get("/api/v1/today/brief", params={"view": "manager"}, headers=H(OP["email"])).json()["view"] == "operator"
    assert client.get("/api/v1/today/brief", headers=H("dh-v@alliedweldingsystems.com", "VIEWER")).json()["cards"] == []


def test_hand_off_is_stored_shown_in_recipients_brief_and_audited(client, auth_enforced):
    to = "dh-b@alliedweldingsystems.com"
    from app.services.coordination import updates
    if not any(p["email"] == to for p in updates.people()):
        from app.core.database import SessionLocal as S
        from app.models.db_models import StaffContactDB
        with S() as db:
            db.add(StaffContactDB(email=to, name="Dee B", active=True))
            db.commit()
    r = client.post("/api/v1/hand-offs", json={"to": to, "note": "Please chase the vendor on JOB-1", "item_kind": "job", "item_ref": "JOB-1"}, headers=H(OP["email"]))
    assert r.status_code == 200, r.text
    assert client.post("/api/v1/hand-offs", json={"to": "nobody@elsewhere.test", "note": "x"}, headers=H(OP["email"])).status_code == 422
    brief = client.get("/api/v1/today/brief", headers=H(to)).json()
    assert any(c["key"] == "handoffs" and "chase the vendor" in c["text"] for c in brief["cards"])
    hid = client.get("/api/v1/hand-offs", headers=H(to)).json()["items"][0]["id"]
    assert client.post(f"/api/v1/hand-offs/{hid}/read", headers=H(OP["email"])).status_code == 404
    assert client.post(f"/api/v1/hand-offs/{hid}/read", headers=H(to)).status_code == 200
    assert client.get("/api/v1/hand-offs", headers=H(to)).json()["count"] == 0
    from app.models.db_models import AuditLogDB
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "HANDOFF_CREATED").count() >= 1


def test_bulk_take_is_per_row_with_version_and_audit(client, auth_enforced):
    a, b, c = _rfq(), _rfq(), _rfq()
    rfqs.update(b["number"], {"owner_email": "someone-else@alliedweldingsystems.com"}, BOSS)
    me = "dh-bulk@alliedweldingsystems.com"
    stale = rfqs.get(c["number"])
    rows = [{"kind": "rfq", "ref": a["number"]}, {"kind": "rfq", "ref": b["number"]}, {"kind": "rfq", "ref": c["number"], "version": "stale"}, {"kind": "rfq", "ref": "RFQ-0000-9"}, {"kind": "mystery", "ref": "1"}]
    out = client.post("/api/v1/bulk/take", json={"rows": rows}, headers=H(me)).json()
    ok = [r["ok"] for r in out["results"]]
    assert ok == [True, False, False, False, False] and out["done"] == 1 and out["failed"] == 4
    assert out["results"][2].get("changed")
    assert rfqs.get(a["number"])["owner_email"] == me and rfqs.get(b["number"])["owner_email"] != me
    assert client.post("/api/v1/bulk/take", json={"rows": rows[:1]}, headers=H("dh-v2@alliedweldingsystems.com", "VIEWER")).status_code == 403
    assert client.post("/api/v1/bulk/explode", json={"rows": rows[:1]}, headers=H(me)).status_code == 422
    from app.models.db_models import AuditLogDB
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "BULK_TAKE").count() >= 5


def test_snippet_fills_and_stays_blind(client, auth_enforced):
    mail_reply.put_template("desk-hello", {"title": "Hello", "subject": "About {job}", "body": "Hello {customer}{vendor},\n\nThanks.\n{signature}"}, BOSS)
    r = _rfq("Snippet Customer")
    out = client.post("/api/v1/snippets/desk-hello/draft", json={"kind": "rfq", "ref": r["number"], "audience": "customer"}, headers=H(OP["email"]))
    assert out.status_code == 200, out.text
    d = out.json()
    assert d["drafted"] and d["to"] == ["q@desk-co.test"] and d["filled"]["customer"] and not d["filled"]["vendor"]
    assert any(s["key"] == "desk-hello" for s in client.get("/api/v1/snippets", headers=H(OP["email"])).json()["snippets"])
    assert client.post("/api/v1/snippets/nope/draft", json={"kind": "rfq", "ref": r["number"]}, headers=H(OP["email"])).status_code == 404


def test_quiet_customers_days_and_chase_draft(client, auth_enforced):
    r = _rfq("Quiet Co", "buyer@quiet-co.test")
    old = workdays.now() - timedelta(days=30)
    with SessionLocal() as db:
        row = db.query(RfqDB).filter(RfqDB.number == r["number"]).first()
        row.status, row.received_at, row.quoted_at = "QUOTE_SENT", old, old
        db.commit()
    q = client.get("/api/v1/quiet-customers", headers=H(OP["email"])).json()
    mine = next(i for i in q["items"] if i["customer"] == "Quiet Co")
    assert mine["days_since_last_touch"] >= 30
    out = client.post("/api/v1/quiet-customers/chase", json={"customer": "Quiet Co"}, headers=H(OP["email"])).json()
    assert out["drafted"] and out["kind"] == "chase" and out["to"] == ["buyer@quiet-co.test"] and out["days_since_last_touch"] >= 30
    rows = client.get("/api/v1/rfqs", params={"open_only": False}, headers=H(OP["email"])).json()["rfqs"]
    assert next(x for x in rows if x["number"] == r["number"])["days_since_last_touch"] >= 30


def test_mail_to_job_suggests_never_autolinks_and_confirm_is_a_person(client, auth_enforced):
    from app.models.db_models import MailLogDB
    from app.services.coordination import jobs

    r = _rfq("Mail Co", "pm@mail-co.test")
    j = jobs.from_rfq(r["id"], BOSS)
    with SessionLocal() as db:
        m1 = MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender="someone@else.test", subject=f"Question about {j['ref']}", direction="in", category="customer", outcome="LOGGED_ONLY")
        m2 = MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender="pm@mail-co.test", subject="Hello there", direction="in", category="customer", outcome="LOGGED_ONLY")
        m3 = MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender="x@nowhere.test", subject="Hi", direction="in", category="other", outcome="LOGGED_ONLY")
        db.add_all([m1, m2, m3])
        db.commit()
        ids = (m1.id, m2.id, m3.id)
    s1 = client.get(f"/api/v1/mail/{ids[0]}/job-link", headers=H(OP["email"])).json()
    assert s1["suggested_job"] == j["ref"] and s1["confidence"] >= 0.9 and s1["why"] and s1["auto_linked"] is False
    s2 = client.get(f"/api/v1/mail/{ids[1]}/job-link", headers=H(OP["email"])).json()
    assert s2["suggested_company"] == "Mail Co" and 0.4 <= s2["confidence"] < 0.9
    s3 = client.get(f"/api/v1/mail/{ids[2]}/job-link", headers=H(OP["email"])).json()
    assert s3["suggested_job"] is None and s3["confidence"] == 0
    assert client.get(f"/api/v1/mail/{ids[0]}/job-link", headers=H(OP["email"])).json()["confirmed"] is False
    ok = client.post(f"/api/v1/mail/{ids[0]}/job-link/confirm", json={"job": j["ref"]}, headers=H(OP["email"]))
    assert ok.status_code == 200
    assert client.get(f"/api/v1/mail/{ids[0]}/job-link", headers=H(OP["email"])).json()["confirmed"] is True
    assert client.post(f"/api/v1/mail/{ids[0]}/job-link/confirm", json={"job": "JOB-0000-000"}, headers=H(OP["email"])).status_code == 404
    assert client.get(f"/api/v1/mail/{ids[0]}/job-link", headers=H("dh-v3@alliedweldingsystems.com", "VIEWER")).status_code == 403
