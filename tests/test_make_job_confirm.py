"""Making the job for a quote request: preview first, confirm for that preview, once only; the person who makes it owns the request. Temp DB."""
import uuid

from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def _rfq(api):
    return api("post", "/rfqs", json={"customer": f"Make Co {uuid.uuid4().hex[:5]}", "subject": f"make {uuid.uuid4().hex[:4]}", "items": [{"description": "plate", "quantity": 2}]}).json()


def test_preview_makes_nothing_and_confirm_makes_it_once_and_claims_the_request(api):
    r = _rfq(api)
    pre = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()
    assert pre["preview"] is True and pre["exists"] is False and pre["will_create"]["customer"] == r["customer"] and pre["will_create"]["sales_order"] is None
    assert api("get", f"/rfqs/{r['id']}", role="MANAGER").json().get("owner_email") in (None, "")
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0                  # the preview made nothing
    wrong = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": True, "version": "stale"})
    assert wrong.status_code in (400, 409, 422)
    made = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json=pre["confirm"]["body"])
    assert made.status_code == 200 and made.json()["ref"]
    again = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": True, "version": "whatever"}).json()
    assert again["ref"] == made.json()["ref"]                                               # once only
    assert api("get", f"/rfqs/{r['id']}", role="MANAGER").json().get("owner_email")         # claimed for whoever made the job
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()["exists"] is True


def test_a_request_with_a_job_is_not_a_take_it_row_any_more(api):
    from app.services import my_day, today_cache

    r = _rfq(api)
    pre = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()
    day = lambda: my_day.items({"email": api.email("OPERATOR"), "role": "OPERATOR"})["items"]  # noqa: E731
    assert any(str(r["id"]) in str(x.get("id")) or r["number"] in str(x.get("sentence")) for x in day())
    api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json=pre["confirm"]["body"])
    today_cache.mark_dirty()
    assert not any(x.get("kind") == "new_request" and (str(r["id"]) in str(x.get("id")) or r["number"] in str(x.get("sentence"))) for x in day())


def test_only_a_manager_previews_confirms_or_makes_a_job(api):
    r = _rfq(api)
    for role in ("OPERATOR", "VIEWER"):
        for body in (None, {"confirm": False}, {"confirm": True, "version": "x"}):
            kw = {"json": body} if body is not None else {}
            assert api("post", f"/jobs/from-rfq/{r['id']}", role=role, **kw).status_code == 403
    from app.core.database import SessionLocal
    from app.models.db_models import JobDB

    with SessionLocal() as db:
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).count() == 0


def test_the_preview_version_changes_when_the_contact_or_the_status_changes(api):
    r = _rfq(api)
    v1 = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        db.get(RfqDB, r["id"]).contact_email = "changed@someone.test"
        db.commit()
    v2 = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()
    assert v1["version"] != v2["version"]
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json=v1["confirm"]["body"] if v1.get("confirm") else {"confirm": True, "version": v1["version"]}).status_code in (400, 409, 422)
    with SessionLocal() as db:
        db.get(RfqDB, r["id"]).status = "NO_BID"
        db.commit()
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()["version"] != v2["version"]


def test_a_job_made_for_someone_elses_request_leaves_its_alerts_and_tells_the_owner(api):
    from app.services import today_cache
    from app.services.coordination import notify

    r = _rfq(api)
    other = api.email("OPERATOR")
    api("patch", f"/rfqs/{r['id']}", role="OPERATOR", json={"owner_email": other})
    pre = api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json={"confirm": False}).json()
    assert api("post", f"/jobs/from-rfq/{r['id']}", role="MANAGER", json=pre["confirm"]["body"]).status_code == 200
    assert (api("get", f"/rfqs/{r['id']}", role="MANAGER").json().get("owner_email") or "").lower() == other.lower()      # not taken over
    from app.core.database import SessionLocal
    from app.models.db_models import NotificationDB

    with SessionLocal() as db:
        assert db.query(NotificationDB).filter(NotificationDB.dedup_key == f"job-from-request:{r['id']}").count() >= 1
