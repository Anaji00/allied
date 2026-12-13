"""A Chase never makes a second message to a vendor about an order that already has one waiting (of any kind of vendor-ship wording). Temp DB, nothing sent."""
import uuid
from datetime import date, timedelta

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _order(monkeypatch, api):
    from app.services import my_day, today_cache  # noqa: F401
    from app.services.coordination import autopilot, vendors

    name = f"Chase Vendor {uuid.uuid4().hex[:5]}"
    from app.services import ai_vendor_reply

    monkeypatch.setattr(ai_vendor_reply, "_vendor_email", lambda n: "sales@chase-vendor.test" if n == name else "")
    monkeypatch.setattr(autopilot, "vendor_email", lambda n: "sales@chase-vendor.test" if n == name else None)
    monkeypatch.setattr(settings, "AUTOPILOT_REVIEWER_EMAILS", api.email("MANAGER"))
    po = str(uuid.uuid4().int % 90000 + 10000)
    j = vendors.create({"vendor": name, "description": "Auger", "po_number": po, "owner_email": api.email("MANAGER"),
                        "ordered_on": (date.today() - timedelta(days=40)).isoformat(), "quoted_lead_days": 30}, {"email": api.email("MANAGER")})
    return name, po, j


def _pending(po, job_id):
    with SessionLocal() as db:
        return [a for a in db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING", AssistantActionDB.tool == "send_email")
                if po in str((a.args or {}).get("subject")) or (a.args or {}).get("_vendor_job_id") == job_id]


def test_an_existing_ask_when_po_ships_draft_blocks_a_second_chase_and_the_row_shows_drafted(api, monkeypatch):
    from app.services import monday_events, my_day, today_cache
    from app.services.coordination import autopilot

    name, po, j = _order(monkeypatch, api)
    intent = autopilot.vendor_chase(j, date.today(), manual=True)
    assert intent is not None
    monday_events._queue_drafts("vendor_follow_up", [intent])
    first = _pending(po, j["id"])
    assert len(first) == 1 and first[0].summary.startswith("Ask ")
    r = api("post", "/ai/vendor-reply-draft", role="MANAGER", json={"vendor_job_id": j["id"], "kind": "chase"})
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["drafted"] is False and body["already_waiting"] is True and body["action_id"] == first[0].id and "already waiting" in body["message"]
    assert len(_pending(po, j["id"])) == 1                                              # no second draft
    today_cache.mark_dirty()
    chase = api("get", "/chase", role="MANAGER").json()
    rows = [x for x in (chase.get("rows") or chase.get("items") or []) if str(x.get("po_number")) == po or str(x.get("id", "")).endswith(f":{j['id']}")]
    assert rows and rows[0].get("draft_id") == first[0].id and rows[0]["send"]["label"] == "Send it"


def test_a_chase_made_here_is_also_not_made_twice(api, monkeypatch):
    name, po, j = _order(monkeypatch, api)
    a = api("post", "/ai/vendor-reply-draft", role="MANAGER", json={"vendor_job_id": j["id"], "kind": "chase"}).json()
    assert a["drafted"] is True
    b = api("post", "/ai/vendor-reply-draft", role="MANAGER", json={"vendor_job_id": j["id"], "kind": "chase"}).json()
    assert b["drafted"] is False and b["already_waiting"] is True and b["action_id"] == a["action_id"]


def test_a_draft_that_only_mentions_the_po_number_does_not_block_a_chase(api, monkeypatch):
    from app.models.db_models import AssistantActionDB
    from app.services import ai_vendor_reply

    name, po, j = _order(monkeypatch, api)
    monkeypatch.setattr(ai_vendor_reply, "_vendor_email", lambda n: "")                      # this vendor has no address on file
    monkeypatch.setattr(ai_vendor_reply, "_po_address", lambda *a, **k: "")

    def pend(to, body, subject="Hello"):
        with SessionLocal() as db:
            db.add(AssistantActionDB(id=uuid.uuid4().hex[:12], tool="send_email", status="PENDING", summary=subject, args={"to": to, "subject": subject, "body": body, "_audience": "vendor"}, user_email=api.email("MANAGER"), user_role="MANAGER"))
            db.commit()

    pend("friend@gmail.test", f"Lunch? PO {po} is a mess")
    pend("sales@other-vendor.test", f"Please quote {po} pieces of plate")                       # the number as a quantity, to another vendor
    assert ai_vendor_reply.waiting_draft(j["id"]) is None
    monkeypatch.setattr(ai_vendor_reply, "_vendor_email", lambda n: "sales@chase-vendor.test" if n == name else "")
    pend("orders@chase-vendor.test", f"Where is PO {po}?")                                      # to that vendor's own domain, naming the PO
    assert ai_vendor_reply.waiting_draft(j["id"]) is not None
