"""Staff see the vendors used on this customer's earlier jobs (no prices); other roles get none. Temp DB."""
import uuid

from tests.test_adversary_po import BOSS
from tests.test_adversary_round55 import api, client, po_limit  # noqa: F401


def test_a_job_suggests_vendors_used_on_the_customers_earlier_jobs_without_prices(api):
    from app.services.coordination import jobs, purchase_orders, rfqs

    cust = f"Suggest Co {uuid.uuid4().hex[:6]}"
    old = jobs.from_rfq(rfqs.create({"customer": cust, "subject": "Hopper liner plate", "items": [{"description": "Hopper liner plate", "quantity": 4}]}, BOSS, announce=False)["id"], BOSS)
    vend = f"Suggested Vendor {uuid.uuid4().hex[:5]}"
    purchase_orders.create(old["ref"], vend, BOSS, lines=[{"description": "Hopper liner plate", "quantity": 4, "unit_cost": 55, "revision": "A"}])
    new = jobs.from_rfq(rfqs.create({"customer": cust, "subject": "Hopper liner plate again", "items": [{"description": "Hopper liner plate", "quantity": 8}]}, BOSS, announce=False)["id"], BOSS)
    got = api("get", f"/jobs/{new['ref']}", role="OPERATOR").json()
    sv = got["suggested_vendors"]
    assert sv and sv[0]["vendor"] == vend and old["ref"] in sv[0]["why"] and "hopper" in sv[0]["why"].lower() and set(sv[0]) == {"vendor", "email", "why"}
    assert "55" not in str(sv)
    assert api("get", f"/jobs/{old['ref']}", role="OPERATOR").json()["suggested_vendors"] == []          # nothing earlier for the first job
    assert "suggested_vendors" not in api("get", f"/jobs/{new['ref']}", role="VIEWER").json()
