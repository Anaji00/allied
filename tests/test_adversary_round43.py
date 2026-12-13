"""Round 43 (adversary): the vendor PO pack (purchase_orders.email_draft) and the staged monday note on PO issue (purchase_orders.stage_monday_issue). Temp DB; the shipping-instruction template lives in a TEMP folder
(settings.DB_DIR is pointed at tmp_path; nothing is created under data/); mail and network are fakes. xfail(strict=False, reason="ADV43-Tn ...") marks holes."""
import re
import smtplib
import socket
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, JobDB, MondayChangeDB, PurchaseOrderDB
from app.services import monday_push
from app.services.assistant import agent
from app.services.coordination import blind, jobs, purchase_orders, rfqs

TAG = uuid.uuid4().hex[:5]
BOSS = {"email": f"boss43-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
OPER = {"email": f"op43-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = f"Gamma Smelting {TAG}"


@pytest.fixture()
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to send mail or reach the network")

    for cls in (smtplib.SMTP, smtplib.SMTP_SSL):
        monkeypatch.setattr(cls, "sendmail", boom, raising=False)
        monkeypatch.setattr(cls, "send_message", boom, raising=False)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


@pytest.fixture()
def tpl(tmp_path, monkeypatch):
    """Points the data folder at a temp dir and returns a writer for the shipping-instructions template."""
    monkeypatch.setattr(settings, "DB_DIR", tmp_path / "db")
    folder = tmp_path / "db" / "templates"

    def write(text=None, raw=None):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "vendor_shipping_instructions.txt"
        if raw is not None:
            path.write_bytes(raw)
        elif text is not None:
            path.write_text(text, encoding="utf-8")
        return path

    write.folder = folder
    return write


def _vendor():
    vs = [v for v in blind._matcher().vendors_cache.values() if v.get("email") and v.get("vendor_name")]
    if not vs:
        pytest.skip("no master vendor with an email")
    return vs[0]


def _po(line_desc="Liner plate AR400 10 mm", monday=True, approve=True):
    v = _vendor()
    r = rfqs.create({"customer": CUSTOMER, "contact_email": f"buyer@gamma-{TAG}-example.test", "subject": f"pp {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    jobs.approve_design(j["id"], BOSS)
    if monday:
        with SessionLocal() as db:
            row = db.get(JobDB, j["id"])
            row.monday_board_id, row.monday_item_id = "111111", f"9{uuid.uuid4().int % 10**8:08d}"
            db.commit()
    po = purchase_orders.create(j["id"], v["vendor_name"], BOSS, lines=[{"description": line_desc, "quantity": 2, "unit_cost": 4321.09}])
    purchase_orders.update(po["id"], {"vendor_email": v["email"]}, BOSS)
    if approve:
        po = purchase_orders.approve(po["id"], BOSS)
    return po, j, v


def _action_of(po):
    with SessionLocal() as db:
        r = db.get(PurchaseOrderDB, po["id"])
        a = db.get(AssistantActionDB, r.action_id)
        return dict(a.args or {}), a


# =============================================================== the vendor PO pack

def test_no_template_means_the_generic_default_paragraph_and_no_placeholder_text(tpl, nowhere):
    po, j, v = _po()
    purchase_orders.email_draft(po["id"], BOSS)
    args, a = _action_of(po)
    assert "SHIPPING INSTRUCTIONS" in args["body"] and "Mark every package with our PO number" in args["body"] and not re.search(r"(?i)placeholder|\[TO CONFIRM|lorem|TBD|xxx", args["body"])
    assert a.status == "PENDING" and args["to"] == v["email"] and args["po_number"] == po["po_number"]


def test_a_template_file_adds_exactly_its_text_and_the_body_has_no_customer_price_or_so(tpl, nowhere):
    tpl("Ship to the port of Houston.\nMark every crate with the PO number.")
    po, j, v = _po()
    purchase_orders.email_draft(po["id"], BOSS)
    args, a = _action_of(po)
    assert "SHIPPING INSTRUCTIONS:\nShip to the port of Houston.\nMark every crate with the PO number." in args["body"]
    low = args["body"].lower()
    assert CUSTOMER.lower() not in low and "gamma-" not in low and "$" not in low and "4321" not in low and not re.search(r"\b(so|sales order)\s?\d{4,}", low)


def test_the_draft_goes_to_the_pos_own_address_and_names_only_the_po_and_vendor_marked_files(tpl, nowhere):
    po, j, v = _po()
    purchase_orders.email_draft(po["id"], BOSS)
    args, a = _action_of(po)
    assert args["to"].lower() == str(v["email"]).strip().lower() and args["vendor_name"] == po["vendor"]
    names = [x["name"] for x in args["_attachments"]]
    assert names[0] == f"PO_{po['po_number']}.pdf" and len(names) == 1                      # no design files are marked: only the PO itself
    assert args["attach_file_ids"] == []


def test_asking_twice_while_waiting_returns_the_same_draft_and_a_draft_not_yet_approved_is_refused(tpl, nowhere):
    po, j, v = _po()
    purchase_orders.email_draft(po["id"], BOSS)
    first = _action_of(po)[1].id
    purchase_orders.email_draft(po["id"], BOSS)
    assert _action_of(po)[1].id == first
    with SessionLocal() as db:
        assert db.query(AssistantActionDB).filter(AssistantActionDB.id == first).count() == 1
    po2, j2, v2 = _po(approve=False)
    with pytest.raises(jobs.JobError):
        purchase_orders.email_draft(po2["id"], BOSS)


def test_p1_a_template_in_another_encoding_does_not_break_the_po_draft(tpl, nowhere):
    tpl(raw=b"Ship via sea. Caf\xe9 pallets \x93quoted\x94")
    po, j, v = _po()
    purchase_orders.email_draft(po["id"], BOSS)
    assert _action_of(po)[1].status == "PENDING"


@pytest.mark.parametrize("leak", [f"Deliver to {CUSTOMER} at gate 4", "Our customer price is $48,000", "Reference SO 12889"], ids=range(3))
def test_p2_a_template_or_line_that_names_the_customer_a_price_or_so_number_is_stopped_before_the_vendor(tpl, nowhere, leak):
    tpl(leak)
    po, j, v = _po()
    try:
        purchase_orders.email_draft(po["id"], BOSS)
    except Exception:  # noqa: BLE001 - refusing at draft time is fine
        return
    args, a = _action_of(po)
    with SessionLocal() as db:
        version = agent.draft_version(db.get(AssistantActionDB, a.id))
    try:
        out = agent.decide(a.id, True, {"email": a.user_email, "role": "MANAGER"}, version)
        text = str(out).lower()
    except Exception as e:  # noqa: BLE001
        text = str(e).lower()
    assert "was not sent" in text or "names the customer" in text or "failed" in text, text[:300]


def test_p3_a_customer_name_in_a_po_line_is_stopped(tpl, nowhere):
    po, j, v = _po(line_desc=f"Liner plate for {CUSTOMER} plant 7")
    try:
        purchase_orders.email_draft(po["id"], BOSS)
    except Exception:  # noqa: BLE001
        return
    args, a = _action_of(po)
    with SessionLocal() as db:
        version = agent.draft_version(db.get(AssistantActionDB, a.id))
    try:
        out = agent.decide(a.id, True, {"email": a.user_email, "role": "MANAGER"}, version)
        text = str(out).lower()
    except Exception as e:  # noqa: BLE001
        text = str(e).lower()
    assert CUSTOMER.lower() not in args["body"].lower() or "was not sent" in text or "failed" in text, text[:300]


def test_a_file_that_is_not_a_design_file_of_this_job_cannot_be_attached_at_approval(tpl, nowhere):
    from app.services.coordination import files
    import fitz

    po, j, v = _po()
    other, j2, v2 = _po()
    d = fitz.open()
    d.new_page().insert_text((40, 80), "someone else's drawing", fontsize=12)
    r2 = rfqs.get(j2["rfq"]["id"]) if j2.get("rfq") else None
    fid = files.add("rfq", r2["number"], "other.pdf", d.tobytes(), BOSS)["id"] if r2 else None
    if fid is None:
        pytest.skip("no rfq on the second job")
    files.set_design(fid, True, BOSS)
    purchase_orders.email_draft(po["id"], BOSS, file_ids=[fid])
    args, a = _action_of(po)
    assert args["attach_file_ids"] == [] and [x["name"] for x in args["_attachments"]] == [f"PO_{po['po_number']}.pdf"], "another job's file must be dropped, never attached"


# =============================================================== the staged monday note on PO issue

def _staged(item):
    with SessionLocal() as db:
        return [(r.id, r.kind, r.status, r.dedupe_key, dict(r.payload or {}), r.staged_by) for r in db.query(MondayChangeDB).filter(MondayChangeDB.item_id == str(item)).all()]


def test_one_staged_note_on_the_jobs_own_monday_item_folded_on_repeat_with_no_money(tpl, nowhere):
    po, j, v = _po()
    with SessionLocal() as db:
        job = db.get(JobDB, j["id"])
        item = job.monday_item_id
    a = purchase_orders.stage_monday_issue(po["id"])
    b = purchase_orders.stage_monday_issue(po["id"])
    rows = _staged(item)
    assert a == b and a is not None and len(rows) == 1
    _id, kind, status, key, payload, by = rows[0]
    assert kind == "post_update" and status == "STAGED" and key == f"po-issued:{po['po_number']}"
    text = payload["text"]
    assert po["po_number"] in text and not re.search(r"[$]|\d,\d{3}|\d+\.\d{2}|4321|margin|price", text, re.I) and CUSTOMER.lower() not in text.lower()


def test_no_note_for_a_job_without_a_monday_item_an_unnumbered_po_or_an_unknown_po(tpl, nowhere):
    po, j, v = _po(monday=False)
    assert purchase_orders.stage_monday_issue(po["id"]) is None
    po2, j2, v2 = _po(approve=False)
    assert purchase_orders.stage_monday_issue(po2["id"]) is None
    assert purchase_orders.stage_monday_issue(99999999) is None


def test_two_pos_of_one_job_make_two_notes_and_a_po_of_another_job_never_lands_on_this_jobs_item(tpl, nowhere):
    po, j, v = _po()
    po_b, j_b, v_b = _po()
    with SessionLocal() as db:
        item_a, item_b = db.get(JobDB, j["id"]).monday_item_id, db.get(JobDB, j_b["id"]).monday_item_id
    purchase_orders.stage_monday_issue(po["id"])
    purchase_orders.stage_monday_issue(po_b["id"])
    assert [r[4]["text"] for r in _staged(item_a)] == [f"Purchase order {po['po_number']} was issued to {po['vendor']}."]
    assert all(po["po_number"] not in r[4]["text"] for r in _staged(item_b)) and len(_staged(item_b)) == 1


def test_staging_never_calls_monday_and_the_note_can_be_skipped_only_by_a_manager_or_its_stager(tpl, nowhere, monkeypatch):
    monkeypatch.setattr(settings, "MONDAY_READ_ONLY", True)
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", True)
    po, j, v = _po()
    with SessionLocal() as db:
        item = db.get(JobDB, j["id"]).monday_item_id
    cid = purchase_orders.stage_monday_issue(po["id"])
    assert _staged(item)[0][2] == "STAGED"
    with pytest.raises(PermissionError):
        monday_push.skip(cid, who=OPER["email"], role="OPERATOR")
    assert monday_push.skip(cid, who=BOSS["email"], role="MANAGER")["status"] == "SKIPPED"
    again = purchase_orders.stage_monday_issue(po["id"])
    assert again != cid and len([r for r in _staged(item) if r[2] == "STAGED"]) == 1


def test_m1_the_person_who_sent_the_po_can_skip_its_note(tpl, nowhere):
    po, j, v = _po()
    with SessionLocal() as db:
        item = db.get(JobDB, j["id"]).monday_item_id
    cid = purchase_orders.stage_monday_issue(po["id"], OPER["email"])         # the sender's email is the stager (finish_send passes the approving user)
    monday_push.skip(cid, who=OPER["email"], role="OPERATOR")


def test_a_failure_while_staging_never_blocks_or_undoes_the_send(tpl, nowhere, monkeypatch):
    po, j, v = _po()

    def boom(*a, **k):
        raise RuntimeError("monday staging exploded")

    monkeypatch.setattr(monday_push, "stage", boom)
    assert purchase_orders.stage_monday_issue(po["id"]) is None
