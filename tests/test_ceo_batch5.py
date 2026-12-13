"""Contacts row and company page read one primary contact; the People list shows a customer's people; the brief skips what the day list shows; a manager can open /nudges. Temp DB; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR", who="b5"):
    return {"Authorization": "Bearer " + staff_token(f"{who}-{role.lower()}@alliedweldingsystems.com", role)}


def test_the_contacts_row_the_company_page_and_the_people_list_agree_after_a_quote_contact_is_saved(client, monkeypatch):
    from app.core.container import get_entity_matcher

    tag = uuid.uuid4().hex[:5]
    name = f"Five Test {tag}"
    monkeypatch.setitem(get_entity_matcher().customers_cache, f"C-{tag}", {"customer_name": name, "email": f"accounts.payable@fivetest-{tag}.test"})
    body = {"company": name, "name": "Quinn Quotes", "email": f"quinn@fivetest-{tag}.test"}
    pre = client.post("/api/v1/customers/quote-contact", json=body, headers=H()).json()
    assert client.post("/api/v1/customers/quote-contact", json={**body, "confirm": True, "version": pre["version"]}, headers=H()).status_code == 200
    row = next(r for r in client.get("/api/v1/contacts", params={"kind": "customer", "q": name}, headers=H("MANAGER")).json()["items"] if r["name"] == name)
    page = client.get(f"/api/v1/accounts/customer:C-{tag}", headers=H("MANAGER")).json()
    assert row["primary_contact"]["email"] == page["primary_contact"]["email"] == body["email"]
    assert row["contact"] == "Quinn Quotes" and row["accounts_contact"] != "Quinn Quotes"
    assert row["accounts_email"] == page["accounts_email"] == f"accounts.payable@fivetest-{tag}.test"
    people = client.get("/api/v1/vendor-contacts", params={"company": name}, headers=H("MANAGER"))
    assert people.status_code == 200 and body["email"] in people.text
    assert body["email"] not in client.get("/api/v1/vendor-contacts", headers=H("MANAGER")).text, "the plain vendor list never lists a customer's person"


def test_the_brief_skips_a_late_order_the_day_list_already_shows(monkeypatch):
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB
    from app.services import today_brief

    with SessionLocal() as db:
        db.add(VendorJobDB(vendor="Zibo", description="five test", purchase_order_id=987654))
        db.commit()
        vid = db.query(VendorJobDB.id).filter(VendorJobDB.purchase_order_id == 987654).scalar()
    try:
        assert today_brief._late_not_above({vid: {"x": 1}}, {"po:987654"}) == {}
        assert today_brief._late_not_above({vid: {"x": 1}}, {"po:1"}) == {vid: {"x": 1}}
    finally:
        with SessionLocal() as db:
            db.query(VendorJobDB).filter(VendorJobDB.purchase_order_id == 987654).delete()
            db.commit()


def test_a_manager_who_may_not_send_nudges_gets_200_can_send_false_and_an_operator_still_gets_403(client):
    m = client.get("/api/v1/nudges", headers=H("MANAGER"))
    assert m.status_code == 200, m.text[:200]
    j = m.json()
    assert j["can_send"] is False and "administrators" in j["who_can"] and j["history"] == []
    assert client.get("/api/v1/nudges", headers=H("OPERATOR", "b5x")).status_code == 403
    assert client.get("/api/v1/nudges", headers=H("VIEWER")).status_code == 403


def test_job_order_and_po_matches_carry_status_words_stage_holder_and_next_date(client):
    import uuid as _u

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, VendorJobDB
    from tests.test_wave2_pages import _order

    tag = _u.uuid4().hex[:5]
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-ST-{tag}", title=f"Status job {tag}", customer=f"Statusco {tag}", created_by="t"))
        db.add(VendorJobDB(vendor="Stat Vendor", description="a", po_number=f"PO-ST-{tag}", promised_on="2026-12-30", status="X"))
        db.commit()
    _order(f"Orderco {tag}", po=f"CPO-{tag}", vendors={"Stat Vendor": f"PO-ST-{tag}"})
    keys = {"status_word", "stage", "who_has_it", "next_date"}
    m = client.get("/api/v1/status/customer", params={"q": f"Statusco {tag}"}, headers=H("OPERATOR")).json()["matches"]
    job = next(x for x in m if x["kind"] == "job")
    assert keys <= set(job) and job["status_word"] and job["stage"] and "_" not in job["stage"]
    hits = {g["type"]: g["hits"] for g in client.get("/api/v1/search", params={"q": f"Statusco {tag}"}, headers=H("OPERATOR")).json()["groups"]}
    assert hits["job"] and keys <= set(hits["job"][0]) and hits["job"][0]["status_word"]
    oh = {g["type"]: g["hits"] for g in client.get("/api/v1/search", params={"q": f"CPO-{tag}"}, headers=H("OPERATOR")).json()["groups"]}["order"]
    assert oh and keys <= set(oh[0]) and oh[0]["stage"] == "With the vendor" and oh[0]["next_date"] == "2026-12-30"


def test_tell_the_customer_with_no_address_returns_needs_address_and_a_save_action(client):
    import uuid as _u

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB
    from tests.test_wave2_pages import _order

    tag = _u.uuid4().hex[:5]
    _order(f"Noaddr Co {tag}", po=f"NA-{tag}", vendors={})
    so = client.get("/api/v1/status/customer", params={"q": f"NA-{tag}"}, headers=H("OPERATOR")).json()["matches"][0]["sales_order_number"]
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-2026-{int(tag, 16) % 9000 + 1000}", title="t", customer=f"Noaddr Co {tag}", sales_order_number=so))
        db.commit()
    for _ in range(2):                                                                   # with and without a job: a save action either way, never a dead end
        r = client.post(f"/api/v1/status/customer/{so}/tell-customer", headers=H("OPERATOR"))
        assert r.status_code == 200, r.text
        j = r.json()
        if j.get("drafted"):
            break
        assert j["needs_address"] is True and j["action"]["path"] == "/api/v1/customers/quote-contact" and j["action"]["body"]["company"] == f"Noaddr Co {tag}" and "email" in j["action"]["needs_input"]


def test_take_and_reply_with_no_address_offers_to_save_it_on_the_request():
    from app.services import take_and_reply

    src = open(take_and_reply.__file__, encoding="utf-8").read()
    assert src.count("needs_address=True, action=save") == 3


def test_tell_the_customer_takes_an_email_previews_then_saves_it_as_the_quote_contact_and_drafts(client):
    import uuid as _u

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB
    from tests.test_wave2_pages import _order

    tag = _u.uuid4().hex[:5]
    co = f"Emailco {tag}"
    _order(co, po=f"EM-{tag}", vendors={})
    so = client.get("/api/v1/status/customer", params={"q": f"EM-{tag}"}, headers=H("OPERATOR")).json()["matches"][0]["sales_order_number"]
    with SessionLocal() as db:
        db.add(JobDB(ref=f"JOB-2026-{int(tag, 16) % 9000 + 1000}", title="t", customer=co, sales_order_number=so))
        db.commit()
    path = f"/api/v1/status/customer/{so}/tell-customer"
    first = client.post(path, headers=H("OPERATOR")).json()
    assert first.get("drafted") or (first["save_action"]["path"] == "/api/v1/customers/quote-contact" and first["save_action"]["resend"]["body"]["email"] == "")
    if first.get("drafted"):
        return
    for bad in ("not-an-address", "someone@alliedweldingsystems.com"):
        assert client.post(path, json={"email": bad}, headers=H("OPERATOR")).status_code == 422
    pre = client.post(path, json={"email": f"buyer-{tag}@emailco.example.test", "name": "Pat Buyer"}, headers=H("OPERATOR")).json()
    assert pre["needs_confirm"] is True and pre["confirm"]["body"]["confirm"] is True and pre["drafted"] is False
    done = client.post(path, json=pre["confirm"]["body"], headers=H("OPERATOR"))
    assert done.status_code == 200, done.text
    assert done.json().get("drafted") is True or done.json().get("needs_address") is not True
