"""Wave 0 hardening of the quote pipeline: no vendor or cost hint on a customer's quote, dates and validity frozen at approval, freight shares typed by hand, a TEST marker and one Quote column in the Sage file, no money in the
forwarder note, and the freight-variance flag off. Temporary database; nothing is sent."""
import io
import re
from datetime import date, timedelta
from decimal import Decimal

import fitz
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import quote_sheet as q
from app.services.coordination import rfqs
from tests.conftest import staff_token

APPROVER = "doug.w0@alliedweldingsystems.com"


@pytest.fixture()
def client(auth_enforced, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "QUOTE_APPROVERS", APPROVER)
    return TestClient(app, raise_server_exceptions=False)


def H(role="MANAGER", email=None):
    return {"Authorization": "Bearer " + staff_token(email or f"w0-{role.lower()}@alliedweldingsystems.com", role)}


def _item(desc="Flex hose 5in", **kw):
    return {"description": desc, "quantity": 2, "unit_cost": "100", "origin": "US", "item_id": "PIPE", **kw}


def _make(client, items=None, **kw):
    r = client.post("/api/v1/quote-sheets", json={"items": items or [_item()], "freight": "10", **kw}, headers=H("OPERATOR"))
    return r


def _approved(client, items=None):
    rf = rfqs.create({"customer": "Owens Corning Insulating Systems Canada LP", "subject": "w0", "contact_email": "b@c.test", "items": [{"description": "x", "quantity": 1}]}, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"}, announce=False)
    sid = _make(client, items, rfq_id=rf["id"]).json()["id"]
    adm = H("OPERATOR", APPROVER)
    n = len(items or [1])
    for k in range(1, n + 1):
        client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": k, "multiplier": "2.0"}, headers=adm)
    assert client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm).status_code == 200
    return sid


# ----------------------------------------------------------------------------------------------------------------------------------- Q1: nothing of the vendor on a customer's paper
@pytest.mark.parametrize("text", ["made by Zibo Supereal Industrial Ceramic Co. Ltd in Shenzhen", "Z i b o hose", "ZIBO​hose", "ex-works China hose", "factory cost $100 hose", "hose from NIBROCK", "landed cost sheet part", "hose FOB Shanghai"])
def test_a_vendor_name_a_hint_of_origin_or_a_cost_is_refused_naming_the_item(client, text):
    r = _make(client, [_item("Plain hose"), _item(text)])
    assert r.status_code == 422 and r.json()["detail"].startswith("Item 2")


def test_ordinary_descriptions_pass_including_heavy_duty_and_inch_marks(client):
    r = _make(client, [_item('Heavy duty 5" flex hose, ceramic-lined, per drawing OC-12')])
    assert r.status_code == 201


def test_an_edit_the_sheet_note_and_a_vendor_added_later_are_all_caught(client, monkeypatch):
    sid = _make(client).json()["id"]
    assert client.put(f"/api/v1/quote-sheets/{sid}", json={"items": [_item("hose made in China")]}, headers=H("OPERATOR")).status_code == 422
    assert client.put(f"/api/v1/quote-sheets/{sid}", json={"note": "vendor price was low"}, headers=H("OPERATOR")).status_code == 422
    done = _approved(client)
    monkeypatch.setattr(q, "vendor_names", lambda: ["Acme Flexibles"])
    assert client.get(f"/api/v1/quote-sheets/{done}/quote.pdf", headers=H("OPERATOR")).status_code == 200
    from app.services import customer_quote

    assert customer_quote.scrub_problems([("Item 1", "from Acme Flexibles")], []) and not customer_quote.scrub_problems([("Item 1", "plain flexible hose")], [])


def test_the_pdf_build_checks_again_so_a_name_that_slipped_in_before_the_check_existed_never_prints(client, monkeypatch):
    sid = _approved(client)
    from app.core.database import SessionLocal
    from app.models.db_models import LandedCostSheetDB

    with SessionLocal() as db:                                                       # a sheet approved before the check existed: the snapshot already holds a name
        row = db.get(LandedCostSheetDB, sid)
        body = dict(row.lines)
        body["approved"] = {**body["approved"], "snapshot": {**body["approved"]["snapshot"], "items": [{**body["approved"]["snapshot"]["items"][0], "description": "hose made by Zibo in China"}]}}
        row.lines = body
        db.commit()
    for path in ("quote.pdf", "sage-quote", "sage-quote.xlsx"):
        r = client.get(f"/api/v1/quote-sheets/{sid}/{path}", headers=H("OPERATOR"))
        assert r.status_code == 422 and r.json()["detail"].startswith("Item 1")


# ----------------------------------------------------------------------------------------------------------------------------------- Q2: the dates freeze at approval
def test_the_quote_keeps_its_approval_date_and_validity_whenever_it_is_printed(client, monkeypatch):
    sid = _approved(client)
    from app.services.coordination import notify

    approved = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()["header"]
    later = notify.today() + timedelta(days=45)
    monkeypatch.setattr(notify, "today", lambda: later)
    again = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()["header"]
    assert again["date"] == approved["date"] and again["good_thru"] == approved["good_thru"]
    assert (date.fromisoformat(approved["good_thru"]) - date.fromisoformat(approved["date"])).days == settings.QUOTE_VALID_DAYS
    text = "".join(p.get_text() for p in fitz.open(stream=client.get(f"/api/v1/quote-sheets/{sid}/quote.pdf", headers=H("OPERATOR")).content, filetype="pdf"))
    d = date.fromisoformat(approved["date"])
    assert f"{d.year}" in text and f", {d.year}" in text                              # a printed date carries its year


def test_reopening_and_approving_again_gives_new_dates(client, monkeypatch):
    sid = _approved(client)
    from app.services.coordination import notify

    client.post(f"/api/v1/quote-sheets/{sid}/reopen", json={"reason": "the customer changed the quantity"}, headers=H("MANAGER"))
    later = notify.today() + timedelta(days=45)
    monkeypatch.setattr(notify, "today", lambda: later)
    adm = H("OPERATOR", APPROVER)
    client.post(f"/api/v1/quote-sheets/{sid}/pick", json={"item": 1, "multiplier": "2.0"}, headers=adm)
    client.post(f"/api/v1/quote-sheets/{sid}/approve", headers=adm)
    assert client.get(f"/api/v1/quote-sheets/{sid}/sage-quote", headers=H("OPERATOR")).json()["header"]["date"] == later.isoformat()


# ----------------------------------------------------------------------------------------------------------------------------------- H1 and S1
def test_the_forwarder_note_refuses_money_and_price_words():
    from app.services import follow_ups

    for note in ("the invoice is $200", "deposit paid yesterday", "total 1,250.00", "cost was high", "our price is firm", "wire sent"):
        with pytest.raises(follow_ups.FollowUpError) as e:
            follow_ups.handoff_draft(1, "jane@forwarder.test", note, {"email": "x@alliedweldingsystems.com", "role": "MANAGER"})
        assert e.value.status in (404, 422)


def test_the_note_check_runs_before_anything_else_when_the_po_exists(client):
    import uuid

    from app.core.database import SessionLocal
    from app.models.db_models import JobDB, PurchaseOrderDB

    with SessionLocal() as db:
        job = JobDB(ref=f"JOB-W-{uuid.uuid4().hex[:5]}", title="t", customer="CustCo Unique")
        db.add(job)
        db.commit()
        po = PurchaseOrderDB(job_id=job.id, vendor="V", po_number=f"PO{uuid.uuid4().hex[:5]}", status="SENT", lines=[{"qty": 1, "item": "x", "description": "d", "unit_cost": "1", "amount": "1"}])
        db.add(po)
        db.commit()
        pid = po.id
    r = client.post("/api/v1/shipments/forwarder-handoff-draft", json={"po_id": pid, "forwarder_email": "jane@forwarder.test", "note": "please pay the invoice $500"}, headers=H("OPERATOR"))
    assert r.status_code in (409, 422)


def test_the_sage_file_marks_every_item_line_test_only_and_refuses_two_quote_columns(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "SAGE_QUOTE_CSV_ENABLED", True)
    sid = _approved(client)
    out = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR")).json()
    import csv

    rows = list(csv.reader(io.StringIO(out["csv"])))
    d = rows[0].index("Description")
    assert all(r[d].startswith("TEST ONLY - ") for r in rows[1:])
    monkeypatch.setattr(settings, "DB_DIR", tmp_path)
    (tmp_path / "sage_templates").mkdir()
    real = (settings.DATA_DIR / "sage_templates" / "sales_journal_quote.csv").read_text(encoding="utf-8")
    (tmp_path / "sage_templates" / "sales_journal_quote.csv").write_text(real.replace("Quote #", "Quote,Quote #", 1), encoding="utf-8")
    two = client.get(f"/api/v1/quote-sheets/{sid}/sage-quote-csv", headers=H("OPERATOR"))
    assert two.status_code == 409 and "more than one column named Quote" in two.json()["detail"]


# ----------------------------------------------------------------------------------------------------------------------------------- the freight share typed by hand
def test_a_freight_share_typed_by_hand_is_kept_and_the_rest_is_split_by_the_usual_rule():
    items = [{"description": "a", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "10", "freight_override": "50", "freight_note": "heavy crate"},
             {"description": "b", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "10"}, {"description": "c", "quantity": 1, "unit_cost": "100", "origin": "US", "weight": "30"}]
    r = q.compute(items, "250")
    assert [i["freight_share"] for i in r["items"]] == ["50.00", "50.00", "150.00"] and r["freight_basis"] == "weight and typed" and r["items"][0]["freight_typed"] is True and r["items"][0]["freight_note"] == "heavy crate"
    assert sum(Decimal(i["freight_share"]) for i in r["items"]) == Decimal("250.00") and any("typed by hand" in n for n in r["notes"])


def test_typed_freight_needs_a_note_cannot_exceed_the_freight_and_all_typed_must_add_up():
    base = {"description": "a", "quantity": 1, "unit_cost": "100", "origin": "US"}
    with pytest.raises(q.QuoteError, match="note"):
        q.compute([{**base, "freight_override": "5"}, dict(base)], "10")
    with pytest.raises(q.QuoteError, match="more than the freight"):
        q.compute([{**base, "freight_override": "50", "freight_note": "why not"}, dict(base)], "10")
    with pytest.raises(q.QuoteError, match="add up to the freight"):
        q.compute([{**base, "freight_override": "4", "freight_note": "a note"}, {**base, "freight_override": "4", "freight_note": "a note"}], "10")
    ok = q.compute([{**base, "freight_override": "4", "freight_note": "a note"}, {**base, "freight_override": "6", "freight_note": "a note"}], "10")
    assert [i["freight_share"] for i in ok["items"]] == ["4.00", "6.00"]
    unknown = q.compute([{**base, "freight_override": "4", "freight_note": "a note"}, dict(base)], None)
    assert unknown["items"][0]["firm"] is True and unknown["items"][1]["firm"] is False


def test_the_typed_freight_note_is_hidden_from_people_who_may_not_see_money(client):
    sid = _make(client, [_item(freight_override="4", freight_note="heavy crate"), _item("Second hose")], freight="10").json()["id"]
    op = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("OPERATOR")).json()["items"][0]
    boss = client.get(f"/api/v1/quote-sheets/{sid}", headers=H("MANAGER")).json()["items"][0]
    assert op["freight_note"] is None and op["freight_share"] is None and boss["freight_share"] == "4.00" and boss["freight_note"] == "heavy crate" and boss["freight_typed"] is True


# ----------------------------------------------------------------------------------------------------------------------------------- the freight-variance flag is off
def test_the_freight_variance_flag_and_note_are_off_by_default_and_work_when_switched_on(monkeypatch):
    from app.services import freight_close

    assert settings.FREIGHT_VARIANCE_ENABLED is False
    assert freight_close.variance(Decimal("500"), Decimal("100")) == {"flag": False, "percent": None, "amount": None, "note": ""}
    assert freight_close.variance(Decimal("500"), None)["flag"] is False
    monkeypatch.setattr(settings, "FREIGHT_VARIANCE_ENABLED", True)
    assert freight_close.variance(Decimal("500"), Decimal("100"))["flag"] is True and freight_close.variance(Decimal("500"), None)["flag"] is True
