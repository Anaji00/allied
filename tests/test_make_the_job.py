"""Make the job at the customer's PO: preview first, once only, manager only, the monday row is only STAGED and never written. Temp DB; nothing is sent."""
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AuditLogDB
from app.services import create_anything, make_the_job
from app.services.coordination import jobs, rfqs
from tests.test_adversary_po import BOSS
from tests.test_po_sent_by_hand import OP

ITEM = "OC755507"                                                                                  # a part in the test catalog


def _rfq():
    return rfqs.create({"customer": "Owens Corning Starr Composites", "subject": f"mj {uuid.uuid4().hex[:5]}", "items": [{"description": "screen", "quantity": 2}]}, BOSS, announce=False)


def _lines():
    return [{"description": ITEM, "quantity": 2, "unit_price": "10.00"}]


@pytest.fixture
def staged(monkeypatch):
    calls = []

    def fake(kind, ref, board, group, user, dry_run=False):
        calls.append({"kind": kind, "ref": ref, "board": board, "dry_run": dry_run})
        return {"staged": not dry_run, "dry_run": dry_run, "name": "row", "message": "ok"}
    monkeypatch.setattr(create_anything, "to_monday_stage", fake)
    monkeypatch.setattr(settings, "MONDAY_PROJECTS_BOARD_ID", "9000001")
    return calls


def test_preview_makes_nothing_and_confirm_makes_the_job_and_sales_order_once(staged):
    r = _rfq()
    body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": _lines()}
    pre = make_the_job.run(None, r["id"], body, BOSS)
    assert pre["preview"] is True and pre["version"] and pre["steps"][-1]["key"] == "monday_row" and pre["monday"]["would_stage"] is True
    assert not staged                                                                                # the job did not exist, so nothing was staged or asked of monday
    with SessionLocal() as db:
        from app.models.db_models import JobDB
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).first() is None                     # preview made no job
    with pytest.raises(make_the_job.MakeJobError) as e:
        make_the_job.run(None, r["id"], body, BOSS, True, "stale")
    assert e.value.status == 409
    done = make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])
    assert done["made"] is True and done["sales_order"] and done["monday"]["staged"] is True and [c["dry_run"] for c in staged] == [False]
    with pytest.raises(make_the_job.MakeJobError) as again:
        make_the_job.run(done["job"], None, body, BOSS, True, pre["version"])
    assert again.value.status == 409 and "already has its sales order" in str(again.value)
    with SessionLocal() as db:
        assert db.query(AuditLogDB).filter(AuditLogDB.action == "JOB_MADE", AuditLogDB.resource_id == done["job"]).count() == 1


def test_only_a_manager_makes_the_job_and_it_needs_the_customers_po(staged):
    r = _rfq()
    with pytest.raises(make_the_job.MakeJobError) as e:
        make_the_job.run(None, r["id"], {"customer_reference": "X1", "lines": _lines()}, OP)
    assert e.value.status == 403
    with pytest.raises(make_the_job.MakeJobError, match="customer's PO"):
        make_the_job.run(None, r["id"], {"lines": _lines()}, BOSS)
    with pytest.raises(make_the_job.MakeJobError, match="no lines|lines yet"):
        make_the_job.run(None, r["id"], {"customer_reference": "X2"}, BOSS)


def test_a_missing_projects_board_is_said_not_hidden_and_the_route_requires_a_manager(client, auth_enforced, monkeypatch):
    from tests.test_money_owed import H

    monkeypatch.setattr(settings, "MONDAY_PROJECTS_BOARD_ID", "")
    r = _rfq()
    body = {"rfq": r["id"], "customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": _lines()}
    assert client.post("/api/v1/jobs/make", json=body, headers=H("OPERATOR")).status_code == 403
    pre = client.post("/api/v1/jobs/make", json=body, headers=H("MANAGER")).json()
    assert pre["preview"] is True and "MONDAY_PROJECTS_BOARD_ID" in pre["monday"]["skipped"]
    done = client.post("/api/v1/jobs/make", json={**body, "confirm": True, "version": pre["version"]}, headers=H("MANAGER"))
    assert done.status_code == 200 and done.json()["made"] is True and "No monday row was staged" in done.json()["message"]
    assert client.post("/api/v1/jobs/make", json={**body, "confirm": True, "version": pre["version"]}, headers=H("MANAGER")).status_code in (409, 422)


def test_make_the_job_lists_every_document_and_makes_vendor_po_drafts_only_with_a_vendor_quote(staged):
    r = _rfq()
    body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": _lines()}
    pre = make_the_job.run(None, r["id"], body, BOSS)
    assert [s["key"] for s in pre["steps"]] == ["job", "sales_order", "packing_list", "order_info_sheet", "vendor_pos", "monday_row"]
    assert pre["vendor_pos"]["drafted"] == [] and "No vendor quote" in pre["vendor_pos"]["skipped"][0]["reason"]
    done = make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])
    assert done["vendor_pos"]["drafted"] == [] and "No vendor quote" in done["message"]
    assert done["documents"]["order_info_sheet"]["path"].endswith("/sales-order/sheet.pdf") and done["documents"]["packing_list"]["path"].endswith("/packing-slip")

    r2 = _rfq()
    j2 = jobs.from_rfq(r2["id"], BOSS)
    with_quote = jobs.record_vendor_quote(j2["ref"], "Quoted Vendor Ltd", {"total": "500.00", "currency": "USD"}, BOSS)
    assert with_quote
    body2 = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": _lines()}
    pre2 = make_the_job.run(j2["ref"], None, body2, BOSS)
    assert [d["vendor"] for d in pre2["vendor_pos"]["drafted"]] == ["Quoted Vendor Ltd"]
    done2 = make_the_job.run(j2["ref"], None, body2, BOSS, True, pre2["version"])
    d = done2["vendor_pos"]["drafted"][0]
    assert d["status"] == "DRAFT" and d["po_id"]
    from app.services.coordination import purchase_orders

    assert purchase_orders.get(d["po_id"])["po_number"] is None                                  # a draft: not approved, no number, nothing sent
    assert len(purchase_orders.for_job(j2["id"])) == 1                                           # no second draft for the same vendor


def test_the_preview_lists_what_will_be_made_and_what_will_not_with_reasons(staged):
    r = _rfq()
    pre = make_the_job.run(None, r["id"], {"customer_reference": "CPO-1", "lines": _lines()}, BOSS)
    assert pre["would_make"] and {"what", "reason"} <= set(pre["skipped"][0]) and any("vendor" in s["what"].lower() or "Purchase" in s["what"] for s in pre["skipped"])


def test_sheet_prices_with_many_decimals_are_rounded_half_up_and_preview_runs_the_confirm_checks(staged, monkeypatch):
    from app.services import customer_quote, job_checklist

    r = _rfq()
    monkeypatch.setattr(job_checklist, "_sheets", lambda row: [(1, True)])
    monkeypatch.setattr(customer_quote, "build", lambda sid: {"items": [{"description": ITEM, "quantity": 2, "unit_price": "3772.9150"}, {"description": ITEM, "quantity": 1, "unit_price": "10.0049"}]})
    body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}"}
    pre = make_the_job.run(None, r["id"], body, BOSS)
    assert [ln["unit_price"] for ln in pre["lines"]] == ["3772.92", "10.00"]                          # half up to the cent, built at preview time
    done = make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])
    assert done["made"] is True and done["sales_order"]
    # a line TYPED with 3 decimals is refused in the preview with the same words the confirm would use: preview and confirm never disagree
    r2 = _rfq()
    with pytest.raises(make_the_job.MakeJobError) as e:
        make_the_job.run(None, r2["id"], {"customer_reference": "CPO-X1", "lines": [{"description": ITEM, "quantity": 1, "unit_price": "3.001"}]}, BOSS)
    assert "to the cent" in str(e.value) and e.value.status == 422


def test_a_line_that_matches_no_catalog_part_is_caught_in_the_preview_with_candidates_and_a_pick_makes_it_confirm(staged):
    r = _rfq()
    body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": [{"description": "Chute liner plate per drawing CL-10", "quantity": 2, "unit_price": "10.00"}]}
    pre = make_the_job.run(None, r["id"], body, BOSS)
    assert pre["ready"] is False and pre["needs_part"] is True and pre["confirm"] is None
    line = pre["lines"][0]
    assert line["needs_part"] is True and line["matched"] is None and len(line["part_candidates"]) >= 1 and line["part_candidates"][0]["name"] and "why" in line["part_candidates"][0]
    with pytest.raises(make_the_job.MakeJobError) as e:                                            # confirming anyway is refused before anything is made, with nothing created
        make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])
    assert e.value.status == 422 and "catalog part" in str(e.value) and "line 1" in str(e.value) and str(e.value) == pre["message"]
    with SessionLocal() as db:
        from app.models.db_models import JobDB
        assert db.query(JobDB).filter(JobDB.rfq_id == r["id"]).first() is None
    picked = {**body, "lines": [{**body["lines"][0], "part": ITEM}]}
    pre2 = make_the_job.run(None, r["id"], picked, BOSS)
    assert pre2["ready"] is True and pre2["lines"][0]["matched"]["item_id"] == ITEM and pre2["confirm"]["body"]["confirm"] is True
    done = make_the_job.run(None, r["id"], picked, BOSS, True, pre2["version"])
    assert done["made"] is True and done["sales_order"]
    # the same pick as a part_choices map (for lines that came from the approved sheet)
    r3 = _rfq()
    via_map = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": [{"description": "Chute liner plate per drawing CL-10", "quantity": 1, "unit_price": "5.00"}], "part_choices": {"1": ITEM}}
    pre3 = make_the_job.run(None, r3["id"], via_map, BOSS)
    assert pre3["ready"] is True and make_the_job.run(None, r3["id"], via_map, BOSS, True, pre3["version"])["made"] is True


def test_every_preview_that_says_ready_confirms_and_a_customer_not_on_the_list_is_refused_in_the_preview(staged):
    for lines in ([{"description": ITEM, "quantity": 1, "unit_price": "1.00"}], [{"description": ITEM, "quantity": 3, "unit_price": "12.50"}, {"description": ITEM, "quantity": 1, "unit_price": "0.01"}]):
        r = _rfq()
        body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": lines}
        pre = make_the_job.run(None, r["id"], body, BOSS)
        assert pre["ready"] is True
        assert make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])["made"] is True
    r = rfqs.create({"customer": "Nobody Listed Inc", "subject": "x", "items": [{"description": "y", "quantity": 1}]}, BOSS, announce=False)
    with pytest.raises(make_the_job.MakeJobError) as e:
        make_the_job.run(None, r["id"], {"customer_reference": "C1", "lines": _lines()}, BOSS)
    assert "isn't on the customer list" in str(e.value)


def test_fuzzed_line_shapes_a_preview_that_is_ready_always_confirms(staged):
    import itertools

    descriptions = [ITEM, "", "   ", "​", "Chute liner plate CL-10", "x" * 400, None]
    quantities = [1, 2, "3", 0, -1, 1.5, "two", None, 10 ** 12]
    prices = ["10.00", "10", "0", "0.00", "3.001", "-1", "abc", None, "1e3", "9999999999"]
    parts = [None, ITEM, "NOPE-NOT-A-PART"]
    confirmed = refused = 0
    for d, q, p, part in itertools.islice(itertools.product(descriptions, quantities, prices, parts), 0, None, 7):          # every 7th combination: a spread of every shape
        r = _rfq()
        body = {"customer_reference": f"CPO-{uuid.uuid4().hex[:6]}", "lines": [{"description": d, "quantity": q, "unit_price": p, "part": part}]}
        try:
            pre = make_the_job.run(None, r["id"], body, BOSS)
        except (make_the_job.MakeJobError, jobs.JobError, ValueError, TypeError):
            refused += 1
            continue
        if pre["ready"] is not True:
            assert pre["confirm"] is None
            continue
        done = make_the_job.run(None, r["id"], body, BOSS, True, pre["version"])                      # a ready preview must never fail here
        assert done["made"] is True
        confirmed += 1
    assert confirmed >= 3 and refused >= 3
