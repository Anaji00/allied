"""Wave 4: ask vendors for a price (one draft per vendor), the shipping-instructions template, and the PO pack's optional shipping paragraph. Temporary database and folders; nothing is sent."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services import vendor_price_request as vpr
from app.services.coordination import jobs, rfqs
from tests.conftest import staff_token

BOSS = {"email": "boss.w4p@alliedweldingsystems.com", "role": "MANAGER"}
CUSTOMER = "Quarry Dust Holdings"


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"w4p-{role.lower()}@alliedweldingsystems.com", role)}


def _job(items=None):
    tag = "".join(chr(97 + int(c, 16) % 26) for c in uuid.uuid4().hex[:5])           # letters only: a name that ends in digits or an exponent-looking token is read differently by the guard, which made this test flaky
    r = rfqs.create({"customer": f"{CUSTOMER} {tag}", "subject": "liner plates", "contact_email": f"b@qd-{tag}.test",
                     "items": items if items is not None else [{"description": "Liner plate 10mm", "quantity": 20}, {"description": "Wear bar", "quantity": 5}]}, BOSS, announce=False)
    return jobs.from_rfq(r["id"], BOSS), r, tag


@pytest.fixture(autouse=True)
def master(monkeypatch):
    """A tiny vendor master: names mapped to the email on file."""
    book = {}

    def lookup(name):
        return book.get(" ".join(str(name).split()).lower(), "")

    monkeypatch.setattr(vpr, "_master_email", lookup)
    return book


def _make():
    j, r, tag = _job()
    return j, r, tag


def test_one_draft_per_vendor_with_the_items_and_no_customer_name_and_nothing_sent(master):
    j, r, tag = _make()
    master.update({"alpha metals": f"q@alpha-{tag}.test", "beta works": f"q@beta-{tag}.test", "bad": "nope", "dup": f"q@alpha-{tag}.test"})
    out = vpr.drafts(j["ref"], [{"vendor": "Alpha Metals", "email": f"q@alpha-{tag}.test"}, {"vendor": "Beta Works", "email": f"q@beta-{tag}.test"}, {"vendor": "Bad", "email": "nope"},
                                {"vendor": "Dup", "email": f"q@alpha-{tag}.test"}], "Please price both lots.", BOSS)
    assert len(out["drafted"]) == 2 and len(out["skipped"]) == 2 and "Nothing was sent" in out["message"]
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, out["drafted"][0]["action_id"])
        assert row.status == "PENDING" and row.args["_audience"] == "vendor"
        body = row.args["body"]
        assert "Liner plate 10mm" in body and "20 x" in body and CUSTOMER not in body and "Please price both lots." in body and "SHIPPING INSTRUCTIONS" in body and "Mark every package with our PO number" in body


def test_a_note_that_names_the_customer_is_refused_per_vendor_and_the_rest_continue(master):
    j, r, tag = _make()
    master["alpha"] = f"q@alpha-{tag}.test"
    out = vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": f"q@alpha-{tag}.test"}], f"This is for {CUSTOMER} {tag}", BOSS)
    assert out["drafted"] == [] and out["skipped"] and "customer" in out["skipped"][0]["reason"].lower()


def test_no_item_lines_builds_one_line_from_the_request_text_or_says_needs_items(master):
    j, r, tag = _job(items=[])
    master["alpha"] = f"q@alpha-{tag}.test"
    out = vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": ""}], "", BOSS)                      # the request has a subject ("liner plates"): used as one line the person can read
    assert out["items_from"] == "request_text" and len(out["drafted"]) == 1
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB

    with SessionLocal() as db:
        row = db.get(RfqDB, r["id"])
        row.subject, row.summary = "", None
        from app.models.db_models import JobDB

        db.query(JobDB).filter(JobDB.ref == j["ref"]).update({JobDB.title: ""})
        db.commit()
    bare = vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": ""}], "", BOSS)
    assert bare["needs_items"] is True and bare["drafted"] == [] and bare["add_items"]["method"] == "PATCH" and bare["add_items"]["path"].endswith(r["number"])
    with pytest.raises(ValueError):
        vpr.drafts(j["ref"], [], "", BOSS)


def test_the_address_must_be_the_one_on_file_and_a_note_with_figures_is_refused(master):
    j, r, tag = _make()
    master["alpha"] = f"q@alpha-{tag}.test"
    out = vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": "attacker@evil.example"}, {"vendor": "Unknown Co", "email": "x@y.test"}], "", BOSS)
    assert out["drafted"] == [] and "not the address on file" in out["skipped"][0]["reason"] and "not in the vendor list" in out["skipped"][1]["reason"]
    ok = vpr.drafts(j["ref"], [{"vendor": "ALPHA", "email": ""}], "", BOSS)                        # no address typed: the one on file is used
    assert ok["drafted"][0]["to"] == f"q@alpha-{tag}.test"
    for note in ("Our margin is 30% so be sharp", "For SO 12889 please hurry", "Ask buyer@x.test"):
        with pytest.raises(ValueError):
            vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": ""}], note, BOSS)


def test_the_shipping_template_is_added_only_when_the_owners_file_exists(tmp_path, monkeypatch, master):
    monkeypatch.setattr(settings, "DB_DIR", tmp_path)
    d = vpr.shipping_template()
    assert d["present"] is True and d["is_default"] is True and d["source"] == "default" and "Generic default" in d["note"] and "PO number" in d["text"]
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / vpr.TEMPLATE_NAME).write_text("Ship FOB the port. Mark nothing.", encoding="utf-8")
    owner = vpr.shipping_template()
    assert owner["present"] is True and owner["is_default"] is False and owner["source"] == "owner_file" and owner["text"].startswith("Ship FOB")
    j, r, tag = _make()
    master["alpha"] = f"q@alpha-{tag}.test"
    out = vpr.drafts(j["ref"], [{"vendor": "Alpha", "email": f"q@alpha-{tag}.test"}], "", BOSS)
    with SessionLocal() as db:
        assert "SHIPPING INSTRUCTIONS:\nShip FOB the port. Mark nothing." in db.get(AssistantActionDB, out["drafted"][0]["action_id"]).args["body"]


def test_the_routes_need_a_login_and_refuse_an_empty_vendor_list(client):
    assert client.post("/api/v1/vendor-price-requests", json={"job": "X", "vendors": []}).status_code in (401, 403)
    j, r, tag = _make()
    assert client.post("/api/v1/vendor-price-requests", json={"job": j["ref"], "vendors": []}, headers=H()).status_code == 422
    assert client.post("/api/v1/vendor-price-requests", json={"job": "JOB-NOPE", "vendors": [{"vendor": "A", "email": "a@b.test"}]}, headers=H()).status_code in (404, 422)
    assert client.get("/api/v1/vendor-price-requests/shipping-template", headers=H()).status_code == 200


def test_issuing_a_po_stages_one_monday_note_and_nothing_goes_to_monday():
    from app.models.db_models import JobDB, MondayChangeDB
    from app.services.coordination import purchase_orders

    assert settings.MONDAY_READ_ONLY is True
    j, r, tag = _make()
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], f"Stage Vendor {tag}", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 10}])
    purchase_orders.update(po["id"], {"vendor_email": f"s@sv-{tag}.test"}, BOSS)
    po = purchase_orders.approve(po["id"], BOSS)
    assert purchase_orders.stage_monday_issue(po["id"]) is None                    # the job is not linked to a monday item: no note
    with SessionLocal() as db:
        jb = db.get(JobDB, j["id"])
        jb.monday_board_id, jb.monday_item_id = "111", f"9{uuid.uuid4().int % 10**7}"
        db.commit()
        item = jb.monday_item_id
    one = purchase_orders.stage_monday_issue(po["id"])
    two = purchase_orders.stage_monday_issue(po["id"])
    assert one and one == two                                                         # a repeat folds into the one waiting
    with SessionLocal() as db:
        rows = db.query(MondayChangeDB).filter(MondayChangeDB.item_id == item).all()
        assert len(rows) == 1 and rows[0].status == "STAGED" and po["po_number"] in rows[0].payload["text"] and "$" not in rows[0].payload["text"]
