"""Round 42 (adversary): wave 4 as it exists in the tree: GET /billing/unbilled and /billing/cash, POST /vendor-price-requests, /reorder-reminders (due, draft), POST /landed-cost/tariffs/import, POST /alerts/test-for.
Not in the tree when I looked (so not probed): the vendor PO pack draft, the vendor directory / staff-account screens, the staged monday job row on PO issue. Temp DB only; fakes for mail/network/engine; nothing is sent.
xfail(strict=False, reason="ADV42-Tn ...") marks holes."""
import json
import re
import socket
import smtplib
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, JobDB, OrderDB, SageInvoiceDB, SagePaymentDB, TariffRateDB
from app.services.coordination import blind, jobs, rfqs
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
BOSS = {"email": f"boss42-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a42-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    return call


@pytest.fixture()
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to send mail or reach the network")

    for cls in (smtplib.SMTP, smtplib.SMTP_SSL):
        monkeypatch.setattr(cls, "sendmail", boom, raising=False)
        monkeypatch.setattr(cls, "send_message", boom, raising=False)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


def _args(aid):
    with SessionLocal() as db:
        a = db.get(AssistantActionDB, aid)
        return dict(a.args or {}), a.status


def _job(customer=None, items=None, so=None):
    r = rfqs.create({"customer": customer or f"Delta Foundry {TAG}", "contact_email": f"buyer@delta-{TAG}-example.test", "subject": f"w4 {uuid.uuid4().hex[:5]}",
                     "items": items or [{"description": "AR400 liner plate 10 mm", "quantity": 4}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    if so:
        with SessionLocal() as db:
            db.get(JobDB, j["id"]).sales_order_number = so
            db.commit()
    return r, j


# =============================================================== billing: unbilled queue and cash

def _delivered_order(so, po, revenue=10250, customer_id="C-DELTA"):
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"B{uuid.uuid4().hex[:6]}", customer_po_number=po, sales_order_number=so, customer_id=customer_id, customer_name="Delta Foundry", total_revenue=revenue, total_expense=7123,
                       gross_margin_pct=30, status="DELIVERED", line_items=[]))
        db.commit()


def test_billing_roles_the_queue_for_staff_amounts_and_cash_for_managers_only(api):
    so = f"7{uuid.uuid4().int % 10**5:05d}"
    r, j = _job(so=so)
    _delivered_order(so, f"PO-{so}")
    assert api("get", "/billing/unbilled", role=None).status_code in (401, 403)
    assert api("get", "/billing/unbilled", role="VIEWER").status_code == 403
    op = api("get", "/billing/unbilled", role="OPERATOR")
    mg = api("get", "/billing/unbilled", role="MANAGER")
    assert op.status_code == 200 and mg.status_code == 200
    mine_op = next(i for i in op.json()["items"] if i["sales_order_number"] == so)
    mine_mg = next(i for i in mg.json()["items"] if i["sales_order_number"] == so)
    assert mine_op["amount_to_bill"] is None and mine_mg["amount_to_bill"] == "10250.00"
    assert "10250" not in op.text and "7123" not in op.text and "margin" not in op.text.lower()
    for role in ("VIEWER", "OPERATOR"):
        assert api("get", "/billing/cash", role=role).status_code == 403
    assert api("get", "/billing/cash", role="MANAGER").status_code == 200 and api("get", "/billing/cash", role=None).status_code in (401, 403)


@pytest.mark.parametrize("params", [{"min_days": -1}, {"min_days": 99999}, {"min_days": "abc"}, {"limit": 0}, {"limit": 501}, {"job": "x" * 25}], ids=range(6))
def test_billing_odd_parameters_are_a_plain_422(api, params):
    path = "/billing/cash" if "limit" in params or "job" in params else "/billing/unbilled"
    out = api("get", path, role="MANAGER", params=params)
    assert out.status_code == 422 and out.status_code != 500


def test_an_invoice_in_sage_removes_the_job_and_the_queue_writes_nothing(api):
    so = f"8{uuid.uuid4().int % 10**5:05d}"
    r, j = _job(so=so)
    _delivered_order(so, f"PO-{so}")
    with SessionLocal() as db:
        before = (db.query(OrderDB).count(), db.query(JobDB).count(), db.query(SageInvoiceDB).count())
        db.add(SageInvoiceDB(invoice_number=f"INV-{so}", customer_id="C-DELTA", invoice_date="2026-11-01", customer_po=f"PO-{so}", sales_order=so, total=10250))
        db.commit()
    queue = api("get", "/billing/unbilled", role="MANAGER").json()["items"]
    assert so not in {i["sales_order_number"] for i in queue}
    with SessionLocal() as db:
        assert (db.query(OrderDB).count(), db.query(JobDB).count(), db.query(SageInvoiceDB).count()) == (before[0], before[1], before[2] + 1)


def test_b1_another_customers_invoice_with_the_same_po_number_does_not_bill_this_job(api):
    so = f"9{uuid.uuid4().int % 10**5:05d}"
    po = f"PO-DUP-{uuid.uuid4().hex[:5]}"
    r, j = _job(so=so)
    _delivered_order(so, po, customer_id="C-DELTA")
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV-OTHER-{so}", customer_id="C-SOMEONE-ELSE", customer_name="Someone Else", invoice_date="2026-11-01", customer_po=po, sales_order="X1", total=999))
        db.commit()
    assert so in {i["sales_order_number"] for i in api("get", "/billing/unbilled", role="MANAGER").json()["items"]}


# =============================================================== ask vendors for a price

def _ask(api, job_ref, vendors, role="OPERATOR", **kw):
    return api("post", "/vendor-price-requests", role=role, json={"job": job_ref, "vendors": vendors, **kw})


def _vendor():
    vs = [v for v in blind._matcher().vendors_cache.values() if v.get("email") and v.get("vendor_name")]
    if not vs:
        pytest.skip("no master vendor with an email")
    return vs[0]


def test_price_request_roles_limits_and_pending_drafts_only(api, nowhere):
    r, j = _job()
    v = _vendor()
    assert _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}], role=None).status_code in (401, 403)
    assert _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}], role="VIEWER").status_code == 403
    assert _ask(api, j["ref"], []).status_code == 422 and _ask(api, j["ref"], "x").status_code == 422
    assert _ask(api, j["ref"], [{"vendor": f"V{i}", "email": f"v{i}@vendor-example.test"} for i in range(11)]).status_code == 422
    assert _ask(api, "JOB-NOPE-1", [{"vendor": v["vendor_name"], "email": v["email"]}]).status_code in (404, 422)
    ok = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}, {"vendor": "Dup", "email": str(v["email"]).upper()}, {"vendor": "Bad", "email": "not-an-address"}, {"vendor": "", "email": "a@b.test"}])
    assert ok.status_code == 200
    body = ok.json()
    assert len(body["drafted"]) == 1 and len(body["skipped"]) == 3 and "Nothing was sent" in body["message"]
    args, status = _args(body["drafted"][0]["action_id"])
    assert status == "PENDING" and args["_audience"] == "vendor" and args["to"] == v["email"] and "SHIPPING INSTRUCTIONS" not in args["body"]


def test_the_draft_names_the_items_but_never_the_customer_a_so_number_or_a_price(api, nowhere):
    v = _vendor()
    r, j = _job()
    out = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}]).json()
    args, _s = _args(out["drafted"][0]["action_id"])
    low = args["body"].lower() + args["subject"].lower()
    assert "delta foundry" not in low and "buyer@delta" not in low and "$" not in args["body"] and re.search(r"\b(so|sales order)\s?\d{4,}", low) is None and "ar400 liner plate" in low


@pytest.mark.parametrize("spelling", ["name", "upper", "spaced", "zero_width", "homoglyph"], ids=range(5))
@pytest.mark.parametrize("where", ["note", "item", "vendor"])
def test_the_customers_name_in_the_note_an_item_or_the_vendor_field_is_refused_in_any_spelling(api, nowhere, spelling, where):
    v = _vendor()
    cust = f"Delta Foundry {TAG}"
    sp = {"name": cust, "upper": cust.upper(), "spaced": " ".join(cust), "zero_width": "​".join(cust), "homoglyph": cust.replace("o", "о").replace("e", "е")}[spelling]
    if where == "item":
        r, j = _job(items=[{"description": f"liner for {sp}", "quantity": 2}])
        out = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}])
    else:
        r, j = _job()
        vend = f"{sp} Supply" if where == "vendor" else v["vendor_name"]
        out = _ask(api, j["ref"], [{"vendor": vend, "email": v["email"]}], **({"note": f"Rush job for {sp}"} if where == "note" else {}))
    assert out.status_code in (200, 422)
    if out.status_code == 200:
        assert not out.json()["drafted"], (where, spelling, out.json())


def test_p1_the_address_must_be_the_vendors_own_from_the_master(api, nowhere):
    v = _vendor()
    r, j = _job()
    out = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": f"attacker@evil-{TAG}.example"}])
    assert out.status_code == 422 or not out.json()["drafted"], out.json()


@pytest.mark.parametrize("note", ["For SO 12889 please hurry", "Our margin is 30% so be sharp", "Customer PO 45009 is the reference"], ids=range(3))
def test_p2_the_note_cannot_carry_an_order_number_margin_or_po_number(api, nowhere, note):
    v = _vendor()
    r, j = _job()
    out = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}], note=note)
    if out.status_code != 200 or not out.json()["drafted"]:
        return
    args, _s = _args(out.json()["drafted"][0]["action_id"])
    assert not re.search(r"SO\s?\d{4,}|\d+%|PO\s?\d{4,}", args["body"]), args["body"]


def test_drawings_marked_for_vendors_are_attached_only_when_verified(api, nowhere, monkeypatch):
    from app.services.coordination import files

    monkeypatch.setattr(settings, "REDACTION_ENFORCED", True)
    v = _vendor()
    r, j = _job()
    import fitz

    d = fitz.open()
    d.new_page().insert_text((40, 80), f"Delta Foundry {TAG} drawing", fontsize=12)
    fid = files.add("rfq", r["number"], "drawing.pdf", d.tobytes(), BOSS)["id"]
    files.set_design(fid, True, BOSS)
    out = _ask(api, j["ref"], [{"vendor": v["vendor_name"], "email": v["email"]}]).json()
    assert not out["drafted"] and out["skipped"], "an unverified customer drawing must stop the draft"


# =============================================================== reorder reminders

def _equip(customer_id, customer, plant, tag, comp, sku, days):
    return SimpleNamespace(customer_id=customer_id, customer_name=customer, plant_location=plant, equipment_tag=tag, component_name=comp, suggested_replacement_sku=sku, days_remaining=days,
                           projected_replacement_date="2026-12-20", estimated_wear_pct=80, alert_level="warning", lifespan_basis="history", lifespan_basis_detail="", last_service_order="SO-1")


class FakeEngine:
    def get_predictive_equipment(self, customer_id=None):
        rows = [_equip("C-A", "Alpha Co", "Main Plant", "A-1", "Alpha chute liner", "LINER-A", 10), _equip("C-A", "Alpha Co", "North Plant", "A-2", "Alpha hopper plate", "PLATE-A", 12),
                _equip("C-B", "Beta Co", "Main Plant", "B-1", "Beta SECRET screw", "SCREW-B", 5)]
        return [r for r in rows if not customer_id or r.customer_id == customer_id]


def test_reorder_roles_and_a_draft_for_one_plant_lists_only_that_plants_parts_with_no_price_or_vendor(api, nowhere, monkeypatch):
    from app.services import reorder_reminders as rr

    monkeypatch.setattr(rr, "_engine", lambda: FakeEngine())
    assert api("get", "/reorder-reminders/due", role=None).status_code in (401, 403)
    assert api("get", "/reorder-reminders/due", role="VIEWER").status_code == 403
    assert api("get", "/reorder-reminders/due", role="OPERATOR").status_code == 200
    out = api("post", "/reorder-reminders/draft", json={"customer_id": "C-A", "plant": "North Plant", "to": "plant@alpha-example.test"})
    assert out.status_code == 200 and out.json()["drafted"] is True
    args, status = _args(out.json()["action_id"])
    assert status == "PENDING" and args["_audience"] == "customer" and "hopper plate" in args["body"] and "chute liner" not in args["body"] and "SECRET" not in args["body"] and "$" not in args["body"]
    for bad in ({"customer_id": "C-A", "plant": "Nowhere", "to": "p@alpha-example.test"}, {"customer_id": "C-A", "plant": "North Plant", "to": "not-an-address"}, {"plant": "North Plant", "to": "p@x.test", "horizon_days": "abc"}):
        assert api("post", "/reorder-reminders/draft", json=bad).status_code in (404, 422), bad


def test_r1_a_draft_without_a_customer_id_never_mixes_two_customers_with_the_same_plant_name(api, nowhere, monkeypatch):
    from app.services import reorder_reminders as rr

    monkeypatch.setattr(rr, "_engine", lambda: FakeEngine())
    out = api("post", "/reorder-reminders/draft", json={"plant": "Main Plant", "to": "plant@beta-example.test"})
    assert out.status_code in (404, 409, 422), "a plant name shared by two customers must not be guessed: " + out.text[:160]


@pytest.mark.parametrize("h", [0, -1, 366, "x", None, 1.5], ids=range(6))
def test_reorder_due_horizon_is_validated(api, monkeypatch, h):
    from app.services import reorder_reminders as rr

    monkeypatch.setattr(rr, "_engine", lambda: FakeEngine())
    out = api("get", "/reorder-reminders/due", params={"horizon_days": h} if h is not None else {})
    assert out.status_code in (200, 422) and out.status_code != 500


# =============================================================== tariff import

HEAD = "category,hs_code,country,rate_percent,effective_from,note\n"


def _imp(api, text, commit=False, role="MANAGER"):
    return api("post", "/landed-cost/tariffs/import", role=role, json={"csv_text": text, "commit": commit})


def test_tariff_import_is_manager_only_checks_first_and_loads_all_or_nothing(api):
    cat = f"steel-pipe-{TAG}"
    good = HEAD + f"{cat},7306,CN,37.5,2025-01-01,from the owner\n"
    for role in ("VIEWER", "OPERATOR"):
        assert _imp(api, good, role=role).status_code == 403
    assert _imp(api, good, role=None).status_code in (401, 403)
    with SessionLocal() as db:
        before = db.query(TariffRateDB).count()
    pre = _imp(api, good)
    assert pre.status_code == 200 and pre.json()["would_add"] == 1 and pre.json()["committed"] is False
    with SessionLocal() as db:
        assert db.query(TariffRateDB).count() == before
    mixed = good + f"{cat}-2,7307,CN,NaN,2025-01-01,\n"
    refused = _imp(api, mixed, commit=True)
    assert refused.status_code == 422 and "Nothing was loaded" in refused.json()["detail"]
    with SessionLocal() as db:
        assert db.query(TariffRateDB).count() == before
    done = _imp(api, good, commit=True)
    assert done.status_code == 200 and done.json()["committed"] is True
    again = _imp(api, good, commit=True).json()
    assert again["would_add"] == 0 and again["already_there"] == 1
    with SessionLocal() as db:
        row = db.query(TariffRateDB).filter(TariffRateDB.category == cat).one()
        assert str(row.rate_percent) in ("37.50", "37.5")


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-1", "501", "abc", "", "1,5", "1e999", "37.5%"], ids=range(9))
def test_a_bad_rate_is_a_plain_problem_line_and_nothing_is_invented(api, bad):
    out = _imp(api, HEAD + f"steel-{TAG},7306,CN,{bad},2025-01-01,\n")
    assert out.status_code == 200 and out.json()["would_add"] == 0 and out.json()["problems"], (bad, out.json())


@pytest.mark.parametrize("csv_text,code", [("", 422), ("category\nx\n", 422), ("rate_percent\n5\n", 422), (HEAD, 422), ("a,b\n1,2\n", 422), (HEAD + "".join(f"c{i},,,5,2025-01-01,\n" for i in range(2001)), 422), ("x" * 600000, 422)], ids=range(7))
def test_wrong_files_are_refused_plainly(api, csv_text, code):
    out = _imp(api, csv_text)
    assert out.status_code in (code, 413) and isinstance(out.json()["detail"], (str, list))


@pytest.mark.parametrize("eff", ["31/12/2025", "2025-13-01", "tomorrow", "2025-02-30", "99999-01-01"], ids=range(5))
def test_a_bad_date_is_a_problem_line(api, eff):
    out = _imp(api, HEAD + f"steel-{TAG},7306,CN,10,{eff},\n").json()
    assert out["would_add"] == 0 and out["problems"]


@pytest.mark.parametrize("country", ["China", "United States", "USA", "C1", "ZZ", "c n"], ids=range(6))
def test_t1_a_country_that_is_not_a_two_letter_code_is_a_problem_line(api, country):
    out = _imp(api, HEAD + f"steel-{TAG},7306,{country},10,2025-01-01,\n").json()
    assert out["would_add"] == 0 and out["problems"], out


def test_formula_text_and_quotes_in_a_tariff_file_do_not_break_the_parser_or_the_database(api):
    out = _imp(api, HEAD + f'"=HYPERLINK(""http://evil.example"",""x"")",7306,CN,10,2025-01-01,"+cmd|\' /C calc\'!A0"\n' + f"steel-{TAG}-b,7306,CN,10,2025-01-01,\"line one\nline two\"\n")
    assert out.status_code == 200 and out.json()["rows"] == 2


# =============================================================== staff test alert

def test_test_alert_is_manager_only_unknown_or_switched_off_people_are_plain_errors_and_no_secret_comes_back(api):
    for role in ("VIEWER", "OPERATOR"):
        assert api("post", "/alerts/test-for", role=role, json={"email": "x@alliedweldingsystems.com"}).status_code == 403
    assert api("post", "/alerts/test-for", role=None, json={"email": "x@alliedweldingsystems.com"}).status_code in (401, 403)
    for email in ("", "nobody@alliedweldingsystems.com", "attacker@evil.example", "a@b.com,c@d.com", None):
        out = api("post", "/alerts/test-for", role="MANAGER", json={"email": email})
        assert out.status_code in (404, 409, 422), (email, out.status_code)
        assert isinstance(out.json()["detail"], str)
    text = api("post", "/alerts/test-for", role="MANAGER", json={"email": "attacker@evil.example"}).text.lower()
    assert "password" not in text and "token" not in text
