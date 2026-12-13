"""Search finds a sales order by its number (whole or part): from the order record or the job it is typed on; staff only, no money. Temp DB."""
import uuid

from app.core.database import SessionLocal
from app.models.db_models import JobDB
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def test_a_sales_order_number_on_a_job_is_found_whole_or_partial_by_staff_only(api):
    from app.services.coordination import jobs, rfqs
    from tests.test_adversary_po import BOSS

    so = f"9{uuid.uuid4().int % 90000 + 10000}"
    job = jobs.from_rfq(rfqs.create({"customer": f"SO Co {uuid.uuid4().hex[:5]}", "subject": "so", "items": []}, BOSS, announce=False)["id"], BOSS)
    with SessionLocal() as db:
        db.query(JobDB).filter(JobDB.ref == job["ref"]).update({"sales_order_number": so})
        db.commit()
    for q in (so, so[:4]):
        r = api("get", f"/search?q={q}", role="OPERATOR").json()
        hits = [h for g in r["groups"] if g["type"] == "sales_order" for h in g["hits"]]
        mine = [h for h in hits if h["ref"] == so]
        assert mine and mine[0]["type"] == "sales_order" and mine[0]["link"] == f"/jobs/{job['ref']}" and "$" not in str(mine[0])
    v = api("get", f"/search?q={so}", role="VIEWER").json()
    assert not [h for g in v["groups"] for h in g["hits"] if so in str(h)]                      # the internal sales order number is not for viewers


def test_every_sales_order_number_the_money_owed_rows_show_is_searchable(api):
    from datetime import date

    from app.models.db_models import SageInvoiceDB, SageOpenOrderDB
    from app.services import money_owed

    so = f"8{uuid.uuid4().int % 90000 + 10000}"
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV-{so}", customer_name="Owed Search Co", invoice_date=date.today().isoformat(), due_date=date.today().isoformat(), sales_order=so, customer_po="4500999", total=1270, amount_due=1270))
        db.add(SageOpenOrderDB(kind="SO", number=f"7{so[1:]}", party_name="Open Co", order_date=date.today().isoformat()))
        db.commit()
    shown = {str(i["sales_order"]) for i in money_owed.summary()["customers_owe_us"]["items"] if i.get("sales_order")}
    assert so in shown
    for n in shown:
        got = api("get", f"/search?q={n}", role="OPERATOR").json()
        assert any(h["ref"] == n for g in got["groups"] if g["type"] in ("sales_order", "order") for h in g["hits"]), n
    mine = [h for g in api("get", f"/search?q=SO-{so}", role="MANAGER").json()["groups"] if g["type"] == "sales_order" for h in g["hits"] if h["ref"] == so][0]
    assert mine["link"] == f"/orders?kind=so&ref={so}" and "1,270" not in str(mine) and "1270" not in str(mine)
    assert any(h["ref"] == f"7{so[1:]}" for g in api("get", f"/search?q=7{so[1:]}", role="OPERATOR").json()["groups"] if g["type"] == "sales_order" for h in g["hits"])
    assert not [h for g in api("get", f"/search?q={so}", role="VIEWER").json()["groups"] for h in g["hits"] if so in str(h)]
