"""One fact, one number: a late vendor order says the same "N days late" on the vendor board, in its alert and in the chase list. Today's approval line for a PO carries vendor, job and, for managers, the amount. Temp DB only."""
import re
from datetime import timedelta

from app.services import lateness
from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP


def H(role, who="on"):
    return {"Authorization": "Bearer " + staff_token(f"{who}-{role.lower()}@alliedweldingsystems.com", role)}


def test_the_helper_counts_calendar_days_past_the_due_date_and_never_negative():
    t = lateness.today()
    assert lateness.days_late(t - timedelta(days=17)) == 17 and lateness.days_late(t) == 0 and lateness.days_late(t + timedelta(days=3)) == 0 and lateness.days_late(None) == 0
    assert lateness.phrase(1) == "1 day late" and lateness.phrase(4) == "4 days late"


def test_every_surface_gives_the_same_days_late(client, auth_enforced):
    from app.services.coordination import ball, notify, vendors

    t = lateness.today()
    v = vendors.create({"vendor": "Number Vendor Ltd", "description": "one number test", "po_number": "98765", "mode": "TRUCK", "ordered_on": (t - timedelta(days=30)).isoformat(),
                        "promised_on": (t - timedelta(days=17)).isoformat()}, OP)
    ball.set_ball("vendor_job", str(v["id"]), BOSS, ball_with="vendor", ball_person="Number Vendor Ltd", note="a firm date")
    board = client.get("/api/v1/vendors", headers=H("MANAGER")).json()
    row = next(j for j in board["jobs"] if j["id"] == v["id"])
    assert row["days_late"] == 17 == lateness.days_late(t - timedelta(days=17))
    vendors.run_checks() if hasattr(vendors, "run_checks") else None
    titles = [n["title"] for n in notify.inbox(BOSS["email"], open_only=True, limit=200) if "one number test" in n["title"]]
    for title in titles:
        assert re.search(r"\((\d+) days\)", title).group(1) == "17"
    chase = client.get("/api/v1/chase", headers=H("MANAGER")).json()["items"]
    mine = [r for r in chase if r["id"] == f"ball:vendor_job:{v['id']}"]
    assert mine and all(r["days_late"] == 17 and r["late_text"] == "17 days late" for r in mine)


def test_vendor_order_chase_row_carries_po_facts_and_money_only_for_managers(client, auth_enforced):
    from app.services import my_day
    from app.services.coordination import ball, vendors
    from tests.test_po_sent_by_hand import _setup

    ref, po = _setup()
    t = lateness.today()
    v = vendors.create({"vendor": "Hand Vendor Ltd", "description": "po facts", "po_number": "PF-1", "mode": "TRUCK", "ordered_on": (t - timedelta(days=5)).isoformat(),
                        "promised_on": (t - timedelta(days=2)).isoformat()}, OP)
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB

    with SessionLocal() as db:
        db.get(VendorJobDB, v["id"]).purchase_order_id = po["id"]
        db.commit()
    ball.set_ball("vendor_job", str(v["id"]), BOSS, ball_with="vendor", ball_person="Hand Vendor Ltd", note="a date")
    mgr = my_day._vendor_job_facts(v["id"], True)
    assert mgr["vendor"] and mgr["po_id"] == po["id"] and mgr["job_ref"] == ref and mgr["open_link"].endswith(f"ref=id-{po['id']}") and "amount" in mgr
    assert "amount" not in my_day._vendor_job_facts(v["id"], False)
    from app.services import today_cache

    today_cache.mark_dirty()                                                  # the rows above were written straight into the services, not through a route
    rows = {r["id"]: r for r in client.get("/api/v1/chase", headers=H("OPERATOR")).json()["items"]}
    row = rows.get(f"ball:vendor_job:{v['id']}")
    assert row and row["vendor"] and "amount" not in row


def test_approve_po_line_carries_vendor_job_amount_and_only_managers_see_it(client, auth_enforced):
    import uuid
    from app.services import my_day
    from app.services.coordination import jobs, purchase_orders, rfqs

    r = rfqs.create({"customer": "Appr Co", "subject": f"appr {uuid.uuid4().hex[:5]}", "items": [{"description": "plate", "quantity": 3}]}, OP, announce=False)
    j = jobs.from_rfq(r["id"], OP)
    jobs.approve_design(j["ref"], BOSS)
    po = purchase_orders.create(j["ref"], "Appr Vendor Ltd", OP, lines=[{"description": "plate", "quantity": 3, "unit_cost": 50, "revision": "A"}])
    rows = my_day.items(BOSS)["items"]
    row = next(x for x in rows if x["id"] == f"approval:po:{po['id']}")
    assert row["vendor"] == "Appr Vendor Ltd" and row["job_ref"] == j["ref"] and row["amount"] == 150 and "plate" in row["line_summary"] and row["open_link"]
    assert not [x for x in my_day.items(OP)["items"] if x["id"] == f"approval:po:{po['id']}"]

