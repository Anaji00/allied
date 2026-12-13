"""CEO batch 4: a machine-readable first-sign-in refusal, ask_a_manager names people (never an address), Contacts count matches its rows, the job's PO chip follows the queued/sent field,
and the order lookup answers in words. Temp DB only; nothing is sent."""
import uuid

from app.config import settings
from tests.test_wave2_pages import H, _order, client  # noqa: F401  (the fixture and helpers of the wave-2 page tests)


def test_who_to_ask_is_a_list_of_names_never_an_address(monkeypatch):
    from app.core.database import SessionLocal
    from app.core.security import hash_password
    from app.models.db_models import UserDB
    from app.services import staff_names, vendor_list_add
    from app.services.coordination import jobs

    monkeypatch.setattr(settings, "AUTOPILOT_REVIEWER_EMAILS", "some.person@gmail.com")
    tag = uuid.uuid4().hex[:5]
    with SessionLocal() as db:
        db.add(UserDB(email=f"kari-{tag}@alliedweldingsystems.com", hashed_password=hash_password("Xx-pass-2026!ab"), full_name=f"Kari Boss {tag}", role="MANAGER"))
        db.commit()
    who = vendor_list_add.who_can_add()
    assert f"Kari Boss {tag}" in who and "@" not in who and "gmail" not in who
    assert "@" not in jobs._reviewer_name() and "gmail" not in jobs._reviewer_name()
    assert staff_names.name_of(f"kari-{tag}@alliedweldingsystems.com") == f"Kari Boss {tag}" and staff_names.name_of("nobody@x.test") == ""


def test_who_to_ask_falls_back_to_the_expected_names_when_there_are_no_managers(monkeypatch):
    from app.services import staff_names

    monkeypatch.setattr(staff_names, "manager_names", lambda limit=3: [])
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_NAMES", "Athish, Doug and Karissa")
    assert staff_names.who_to_ask() == "Athish, Doug and Karissa"
    monkeypatch.setattr(settings, "EXPECTED_ADMIN_NAMES", "ops@gmail.com")
    assert staff_names.who_to_ask() == "a manager"


def test_contacts_count_matches_the_rows_and_total_covers_the_request_only_customers(client):
    tag = uuid.uuid4().hex[:5]
    for i in range(2):
        r = client.post("/api/v1/rfqs", json={"customer": f"CountOnly{tag}{i} Fabrication", "subject": "x", "contact_email": f"b{i}@countonly{tag}.test"}, headers=H("MANAGER"))
        assert r.status_code in (200, 201), r.text
    plain = client.get("/api/v1/contacts", params={"kind": "customer", "q": f"CountOnly{tag}"}, headers=H("OPERATOR")).json()
    assert plain["count"] == len(plain["items"]) == 0
    more = client.get("/api/v1/contacts", params={"kind": "customer", "q": f"CountOnly{tag}", "include_requests": True}, headers=H("OPERATOR")).json()
    assert more["count"] == len(more["items"]) == 2 and more["total"] == 2 and more["request_only"] == 2
    allrows = client.get("/api/v1/contacts", params={"kind": "customer", "include_requests": True, "limit": 3}, headers=H("OPERATOR")).json()
    assert allrows["count"] == len(allrows["items"]) <= 3 and allrows["total"] >= allrows["count"]


def test_the_job_po_chip_says_waiting_to_send_while_the_po_is_only_queued(client, monkeypatch):
    from app.services.outbound_email_service import outbound_email_service
    from tests.test_adversary_po import FakeMail
    from tests.test_po_sent_by_hand import _setup

    fake = FakeMail(status="DRAFTED")
    monkeypatch.setattr(outbound_email_service, "send_purchase_order", fake.send_purchase_order)
    monkeypatch.setattr(outbound_email_service, "status", lambda: {"mode": "DRAFT_ONLY", "redirect_to": None, "detail": "off"}, raising=False)
    ref, po = _setup()
    shown = client.post(f"/api/v1/purchase-orders/{po['id']}/send", json={}, headers=H("MANAGER")).json()
    client.post(f"/api/v1/purchase-orders/{po['id']}/send", json=shown["confirm"]["body"], headers=H("MANAGER"))
    job = client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()
    assert job["po_chip"] == "Waiting to send" and "PO_ISSUED" not in job["done"]
    row = next(s for s in job["stages"] if s["stage"] == "PO_ISSUED")
    assert row["done"] is False and "Waiting to send" in row["stage_word"]
    client.post(f"/api/v1/purchase-orders/{po['id']}/mark-sent", json={"how": "email", "when": None, "note": "sent myself"}, headers=H("MANAGER"))
    assert client.get(f"/api/v1/jobs/{ref}", headers=H("MANAGER")).json()["po_chip"] != "Waiting to send"


def test_where_is_the_order_answers_in_words_with_stage_holder_and_next_date(client):
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB

    po = f"WORDS-{uuid.uuid4().hex[:5]}"
    with SessionLocal() as db:
        db.add(VendorJobDB(vendor="Words Vendor", description="a", po_number="PO-WORDS-1", promised_on="2026-12-30", status="X"))
        db.commit()
    _order("Words Co", po=po, vendors={"Words Vendor": "PO-WORDS-1"})
    m = client.get("/api/v1/status/customer", params={"q": po}, headers=H("OPERATOR")).json()["matches"][0]
    assert m["status_word"] and "_" not in m["status_word"] and m["status_word"] != m["status"].upper()          # plain words, not the bare code
    assert m["stage"] == "With the vendor" and "Words Vendor" in m["who_has_it"] and m["next_date"] == "2026-12-30" and m["next_date_label"] == "Expected"
    bare = _order("Nothing Yet Co", po=f"NY-{uuid.uuid4().hex[:5]}", vendors={})
    n = client.get("/api/v1/status/customer", params={"q": "Nothing Yet Co"}, headers=H("OPERATOR")).json()["matches"][0]
    assert n["stage"] == "Order received" and "nothing has been ordered" in n["who_has_it"] and n["next_date"] is None and bare is not None
