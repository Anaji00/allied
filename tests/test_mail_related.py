"""Every mail row (and a draft reply) carries `related` ids when the mail is KNOWN to belong to a job or request; null otherwise, never a guess. Temp DB."""
import uuid

from app.core.database import SessionLocal
from app.models.db_models import MailLogDB
from app.services import mail_to_job
from app.services.coordination import jobs, rfqs
from tests.test_adversary_po import BOSS


def _mail(subject, sender="someone@elsewhere.test", summary=""):
    with SessionLocal() as db:
        m = MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender=sender, recipients="ops@alliedweldingsystems.com", subject=subject, summary=summary, direction="INBOUND",
                      category="other", outcome="LOGGED_ONLY")
        db.add(m)
        db.commit()
        return m.id


def test_a_mail_naming_a_job_or_request_gets_ids_and_a_vague_one_gets_nulls():
    r = rfqs.create({"customer": "Rel Co", "subject": f"rel {uuid.uuid4().hex[:5]}", "contact_email": "buyer@rel-co.test", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    named_job, named_rfq, vague = _mail(f"About {j['ref']}", sender="buyer@rel-co.test"), _mail(f"Question on {r['number']}", sender="colleague@rel-co.test"), _mail("Hello, any news?", sender="rel@rel-co.test")
    stranger = _mail(f"About {j['ref']} and {r['number']}", sender="stranger@evil.test")
    rel = mail_to_job.related_many([named_job, named_rfq, vague, stranger])
    assert rel[stranger] == {"job_id": None, "job_ref": None, "rfq_id": None, "rfq_number": None}            # a stranger naming the job is not linked
    assert rel[named_job] == {"job_id": j["id"], "job_ref": j["ref"], "rfq_id": r["id"], "rfq_number": r["number"]}
    assert rel[named_rfq]["job_ref"] == j["ref"] and rel[named_rfq]["rfq_number"] == r["number"]
    assert rel[vague] == {"job_id": None, "job_ref": None, "rfq_id": None, "rfq_number": None}


def test_the_mail_list_route_adds_related_for_staff(client, auth_enforced):
    from tests.test_money_owed import H

    r = rfqs.create({"customer": "Rel Co", "subject": f"rel {uuid.uuid4().hex[:5]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    mid = _mail(f"Re {j['ref']} drawing", sender="staff@alliedweldingsystems.com")
    res = client.get("/api/v1/mail", params={"include_quiet": "true", "q": j["ref"]}, headers=H("OPERATOR"))
    assert res.status_code == 200
    row = next(x for x in res.json()["mail"] if x["id"] == mid)
    assert row["related"]["job_ref"] == j["ref"] and "$" not in str(row["related"])
    assert client.get("/api/v1/mail", headers=H("VIEWER")).status_code == 403
