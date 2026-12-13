"""Backend items from the secretary walkthrough: Sage not ready, job Owner/Due, chase action and kind, new unowned requests, ball sentence, stage wording, add-person. Temp DB; nothing sent."""
import uuid

from tests.conftest import staff_token
from tests.test_adversary_po import BOSS, OP, _job


def H(role, who="wb"):
    return {"Authorization": "Bearer " + staff_token(f"{who}-{role.lower()}@alliedweldingsystems.com", role)}


# ---- Sage: not ready yet
def test_sage_lists_orders_that_are_not_ready_with_the_reason():
    from app.core.database import SessionLocal
    from app.models.db_models import OrderDB
    from app.services import sage_export_service as svc

    tag = uuid.uuid4().hex[:5]
    with SessionLocal() as db:
        db.add(OrderDB(order_id="OID" + tag, customer_id="CID" + tag, customer_name="Acme " + tag, customer_po_number="CPO" + tag, sales_order_number="SO-NR" + tag, status="PENDING", po_date="12/01/26",
                       line_items=[{"item_id": "A1", "quantity": 1, "unit_price": None, "preferred_vendor": "ZIBO", "unit_cost": None}], purchase_orders={"ZIBO": "9260"}))
        db.commit()
        rows = svc.not_ready_orders(db)
    mine = [r for r in rows if r["sales_order_number"] == "SO-NR" + tag]
    texts = {r["text"] for r in mine}
    assert f"SO SO-NR{tag}: no prices" in texts and "PO 9260: no prices" in texts


def test_sage_overview_carries_not_ready(client, auth_enforced):
    body = client.get("/api/v1/sage/export/overview", headers=H("MANAGER")).json()
    assert isinstance(body["not_ready"], list) and "not_ready_text" in body


# ---- job Owner and Due
def test_job_owner_and_due_are_versioned_and_role_checked(client, auth_enforced):
    _r, j = _job()
    ref = j["ref"]
    f = client.get(f"/api/v1/records/job/{ref}/fields", headers=H("MANAGER")).json()
    assert {"owner_email", "due_at"} <= {x["field"] for x in f["fields"]} and f["version"]
    no_ver = client.patch(f"/api/v1/records/job/{ref}", json={"field": "due_at", "text": "2027-03-01"}, headers=H("OPERATOR"))
    assert no_ver.status_code == 428
    ok = client.patch(f"/api/v1/records/job/{ref}", json={"field": "due_at", "text": "2027-03-01", "version": f["version"]}, headers=H("OPERATOR"))
    assert ok.status_code == 200 and ok.json()["now"] == "2027-03-01"
    stale = client.patch(f"/api/v1/records/job/{ref}", json={"field": "due_at", "text": "2027-03-05", "version": f["version"]}, headers=H("OPERATOR"))
    assert stale.status_code == 409
    v2 = client.get(f"/api/v1/records/job/{ref}/fields", headers=H("MANAGER")).json()["version"]
    me = "wb-operator@alliedweldingsystems.com"
    take = client.patch(f"/api/v1/records/job/{ref}", json={"field": "owner_email", "text": me, "version": v2}, headers=H("OPERATOR"))
    assert take.status_code == 200, take.text
    v3 = client.get(f"/api/v1/records/job/{ref}/fields", headers=H("MANAGER")).json()["version"]
    other = client.patch(f"/api/v1/records/job/{ref}", json={"field": "owner_email", "text": BOSS["email"], "version": v3}, headers=H("OPERATOR"))
    assert other.status_code == 403


# ---- Chase
def test_chase_kind_drafts_a_vendor_blind_message():
    from app.services import ai_vendor_reply

    assert "chase" in ai_vendor_reply.KINDS
    mail = ai_vendor_reply.compose("chase", {"po_number": "9260", "promised_on": "2026-12-10"})
    assert "not heard back" in mail["body"] and "PO 9260" in mail["body"] and "$" not in mail["body"]


def test_waiting_on_others_vendor_rows_get_a_chase_action():
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB
    from app.services import my_day

    with SessionLocal() as db:
        v = VendorJobDB(vendor="ZIBO", description="liner", po_number="9261", ordered_on="2026-11-01", status="Ordered")
        db.add(v)
        db.commit()
        vid = v.id
    out = my_day.chase(BOSS)
    rows = [r for key in ("rows", "items") for r in out.get(key, []) if r.get("id") == f"ball:vendor_job:{vid}"]
    assert rows and rows[0]["chase"]["body"] == {"vendor_job_id": vid, "kind": "chase"} and rows[0]["chase"]["method"] == "POST"


# ---- New unowned requests count under Needs you
def test_new_unowned_request_is_a_needs_you_row():
    from app.services import my_day
    from app.services.coordination import rfqs

    r = rfqs.create({"customer": "Zed Co", "subject": "new thing " + uuid.uuid4().hex[:4], "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    out = my_day.items(OP)
    row = [x for x in out["items"] if x["id"] == f"rfq:{r['id']}"]
    assert row and row[0]["primary_action"]["body"]["field"] == "owner_email" and out["need_action"] >= 1
    rfqs.update(r["id"], {"owner_email": OP["email"]}, BOSS)
    assert not [x for x in my_day.items(OP)["items"] if x["id"] == f"rfq:{r['id']}"]


# ---- Ball sentence has no blank name
def test_ball_sentence_never_reads_with_comma_us():
    from app.services.coordination import ball

    assert ball._who({"ball_name": "", "ball_label": "us"}) == "us"
    assert ball._who({"ball_name": "Helen", "ball_label": "a vendor"}) == "Helen, a vendor"


# ---- Stage data
def test_stage_states_after_design_approval():
    from app.services.coordination import jobs

    _r, j = _job(approved=True)
    full = jobs.get(j["id"])
    texts = [n["text"] for n in full["next_steps"]]
    assert not any("Draft the CAD" in t for t in texts)
    stages = {s["stage"]: s for s in full["stages"]}
    assert stages["DESIGN_APPROVED"]["done"] and not stages["DESIGN_APPROVED"]["skipped"]
    assert stages["CUSTOMER_QUOTED"]["skipped"] is False
    _r2, j2 = _job(approved=False)
    assert any("Draft the CAD" in n["text"] for n in jobs.get(j2["id"])["next_steps"])


def test_one_wording_for_purchase_order_issued():
    from app.core import status_words

    assert status_words.word("job_stage", "PO_ISSUED") == "Purchase order issued"


def test_engineer_check_after_approval_does_not_read_not_asked_yet(client, auth_enforced):
    _r, j = _job(approved=True)
    out = client.get(f"/api/v1/gates/job/{j['id']}", headers=H("MANAGER")).json()
    assert out["status"]["1"]["status_word"] == "Not asked: the design was approved on the job"
    _r2, j2 = _job(approved=False)
    assert client.get(f"/api/v1/gates/job/{j2['id']}", headers=H("MANAGER")).json()["status"]["1"]["status_word"] == "Not asked yet"


# ---- Add person, channels
def test_add_person_with_alert_flag_and_change_channels(client, auth_enforced):
    mail = f"new-{uuid.uuid4().hex[:6]}@alliedweldingsystems.com"
    r = client.post("/api/v1/alerts/contacts/person", json={"name": "Nina New", "email": mail, "tell_about_late_work": True}, headers=H("MANAGER"))
    assert r.status_code == 200 and r.json()["created"] and r.json()["tell_about_late_work"] is True
    assert client.post("/api/v1/alerts/contacts/person", json={"name": "N", "email": mail}, headers=H("OPERATOR")).status_code == 403
    assert client.post("/api/v1/alerts/contacts/person", json={"name": "N", "email": "bad"}, headers=H("MANAGER")).status_code == 422
    c = client.patch(f"/api/v1/alerts/contacts/{mail}/channels", json={"channels": ["sms"]}, headers=H("MANAGER"))
    assert c.status_code == 422                                              # a text needs a phone
    c = client.patch(f"/api/v1/alerts/contacts/{mail}/channels", json={"channels": ["email", "sms"], "phone": "+12055550100", "tell_about_late_work": False}, headers=H("MANAGER"))
    assert c.status_code == 200 and c.json()["channels"] == ["email", "sms"] and c.json()["tell_about_late_work"] is False
    assert client.patch("/api/v1/alerts/contacts/nobody@alliedweldingsystems.com/channels", json={"channels": ["email"]}, headers=H("MANAGER")).status_code == 404


# ---- Log a call on the company page
def test_log_a_call_note_or_meeting_on_a_company(client, auth_enforced):
    from app.services import accounts

    rows = accounts.listing(BOSS, kind="customer", limit=5)["items"]
    assert rows
    cid = rows[0]["id"]
    op, mg = H("OPERATOR"), H("MANAGER")
    r = client.post(f"/api/v1/accounts/{cid}/notes", json={"kind": "call", "text": "Spoke to Dana. They will pay $12,500 on the quote.", "when": "2026-12-04T14:30"}, headers=op)
    assert r.status_code == 200, r.text
    assert "12,500" not in r.json()["text"] and r.json()["kind"] == "call"
    tl_op = client.get(f"/api/v1/accounts/{cid}/timeline?kinds=call", headers=op).json()["events"]
    assert any("logged a call" in e["title"] and "12,500" not in e["sub"] for e in tl_op)
    tl_mg = client.get(f"/api/v1/accounts/{cid}/timeline?kinds=call", headers=mg).json()["events"]
    assert any("12,500" in e["sub"] for e in tl_mg)
    assert client.post(f"/api/v1/accounts/{cid}/notes", json={"kind": "call", "text": "x"}, headers=H("VIEWER")).status_code == 403
    assert client.post(f"/api/v1/accounts/{cid}/notes", json={"kind": "visit", "text": "x"}, headers=op).status_code == 422
    assert client.post(f"/api/v1/accounts/{cid}/notes", json={"kind": "note", "text": "  "}, headers=op).status_code == 422
    assert client.post(f"/api/v1/accounts/{cid}/notes", json={"kind": "note", "text": "x", "when": "2999-01-01"}, headers=op).status_code == 422
    assert client.post("/api/v1/accounts/customer:nosuchcompany/notes", json={"kind": "note", "text": "x"}, headers=op).status_code == 404


# ---- Customer invoice method (optional master-list columns; temp files only)
def _temp_customers(tmp_path, monkeypatch, with_columns=True):
    import csv

    from app.config import settings
    from app.core.container import get_entity_matcher

    f = tmp_path / "master_customers.csv"
    head = ["customer_id", "customer_name", "billing_address", "shipping_address", "payment_terms", "sales_rep", "email", "contact_name", "shipping_method"]
    rows = [{"customer_id": "C1", "customer_name": "Acme Coupa Co", "billing_address": "1 A St", "shipping_address": "1 A St", "payment_terms": "Net 30 Days", "sales_rep": "K", "email": "ap@acme.com",
             "contact_name": "Dana", "shipping_method": "MOTOR FRT"}]
    if with_columns:
        head += ["invoice_method", "invoice_instructions"]
        rows[0].update({"invoice_method": "portal", "invoice_instructions": "This customer uses Coupa: upload the invoice to their portal"})
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=head)
        w.writeheader()
        w.writerows(rows)
    m = get_entity_matcher()
    monkeypatch.setattr(settings, "MASTER_CUSTOMERS_PATH", f)
    monkeypatch.setattr(m, "customers_path", f)
    saved = dict(m.customers_cache)
    m.customers_cache = {r["customer_id"]: r for r in rows}
    return m, saved, f


def test_invoice_method_is_read_from_the_master_list_and_missing_columns_still_work(tmp_path, monkeypatch):
    from app.services import customer_invoicing

    m, saved, _f = _temp_customers(tmp_path, monkeypatch)
    try:
        got = customer_invoicing.for_customer("Acme Coupa Co")
        assert got["invoice_method"] == "portal" and "Coupa" in got["invoice_sentence"]
        assert customer_invoicing.for_customer("C1")["invoice_method"] == "portal"
        m.customers_cache = {"C1": {"customer_id": "C1", "customer_name": "Acme Coupa Co"}}          # a file without the columns
        none = customer_invoicing.for_customer("C1")
        assert none == {"invoice_method": "", "invoice_instructions": "", "invoice_sentence": ""}
        assert customer_invoicing.of_row({"invoice_method": "SAP"})["invoice_sentence"].startswith("This customer wants the invoice sent through SAP")
        assert customer_invoicing.for_customer("nobody")["invoice_method"] == ""
    finally:
        m.customers_cache = saved


def test_manager_sets_invoice_method_and_account_page_returns_it(client, auth_enforced, tmp_path, monkeypatch):
    m, saved, f = _temp_customers(tmp_path, monkeypatch, with_columns=False)
    try:
        mg, op = H("MANAGER"), H("OPERATOR")
        f1 = client.get("/api/v1/records/customer/C1/fields", headers=mg).json()["fields"]
        assert {"invoice_method", "invoice_instructions"} <= {x["field"] for x in f1}
        assert client.patch("/api/v1/records/customer/C1", json={"field": "invoice_method", "text": "portal"}, headers=op).status_code == 403
        r = client.patch("/api/v1/records/customer/C1", json={"field": "invoice_method", "text": "portal"}, headers=mg)
        assert r.status_code == 200, r.text
        r = client.patch("/api/v1/records/customer/C1", json={"field": "invoice_instructions", "text": "Upload to Coupa"}, headers=mg)
        assert r.status_code == 200, r.text
        assert "invoice_method" in f.read_text(encoding="utf-8").splitlines()[0]                    # the rewrite keeps the new columns (temp file)
        acct = client.get("/api/v1/accounts/customer:C1", headers=op).json()
        assert acct["invoice_method"] == "portal" and acct["invoice_instructions"] == "Upload to Coupa"
    finally:
        m.customers_cache = saved


def test_after_delivery_ready_item_carries_the_invoice_facts(tmp_path, monkeypatch):
    from app.services import customer_invoicing

    assert customer_invoicing.for_shipment("not a po ref")["customer"] is None


def test_order_for_a_customer_not_on_the_list_names_the_customer_problem(client, auth_enforced):
    r = client.post("/api/v1/orders/process", json={"customer_name": "Zzyzx Nonexistent Holdings", "customer_po_number": "ZZ-1", "shipping_address": "1 A St, Houston, TX 77001",
                                                    "line_items": [{"raw_item_text": "OC755507", "quantity": 1, "unit_price": "10.00"}]}, headers=H("OPERATOR"))
    assert r.status_code in (400, 404, 422), r.text
    assert "isn't on the customer list" in r.text and "catalog" not in r.text.lower()


def test_daily_summary_lists_a_new_request_nobody_owns():
    from app.services.coordination import rfqs

    r = rfqs.create({"customer": "Summary Test Co", "contact_email": "x@summary-test.example", "subject": "Need plates", "summary": "x"}, {"email": "rfq-form@allied", "role": "SYSTEM"}, source="form")
    lines = rfqs.for_summary()
    assert any(r["number"] in ln and "nobody has taken it" in ln for ln in lines)


def test_sections_by_stage_and_no_ask_vendor_after_the_customer_ordered():
    from app.services.coordination import jobs

    assert jobs.sections_for("RFQ") == {"vendor_orders": False, "forwarder": False, "ask_vendors": True}
    assert jobs.sections_for("PO_ISSUED") == {"vendor_orders": True, "forwarder": True, "ask_vendors": False}
    assert jobs.sections_for("SO_CREATED")["ask_vendors"] is False and jobs.sections_for("VENDOR_QUOTE")["forwarder"] is False


def test_since_for_the_jobs_board_is_an_empty_200(client, auth_enforced):
    for ref in ("jobs",):
        r = client.get("/api/v1/since", params={"kind": "board", "ref": ref}, headers=H("OPERATOR"))
        assert r.status_code == 200 and r.json()["count"] == 0 and r.json()["changes"] == []
    assert client.get("/api/v1/since", params={"kind": "job", "ref": "NOPE-0"}, headers=H("OPERATOR")).status_code == 404
    assert client.get("/api/v1/since", params={"kind": "board", "ref": "424242"}, headers=H("OPERATOR")).status_code == 404       # a board that really is unknown is still a 404
