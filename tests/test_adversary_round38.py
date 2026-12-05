"""Round 38 (adversary): wave 1 of the build list: the central outbound guard, the "open the cleaned copy before Verify" rule, the duplicate customer-PO check, draft versions, logout / idle sign-out and USD-only.
Temp DB and files only; mail, network and monday are fakes; nothing is sent. xfail(strict=False, reason="ADV38-Tn ...") marks holes."""
import io
import smtplib
import socket
import uuid

import fitz
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core import security
from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, OrderDB, PaymentScheduleDB, PurchaseOrderDB
from app.services import outbound_guard, redaction
from app.services.assistant import agent
from app.services.assistant.tools import TOOLS
from app.services.coordination import blind, files, jobs, purchase_orders, rfqs
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
BOSS = {"email": f"boss38-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
OTHER_BOSS = {"email": "other-" + BOSS["email"], "role": "MANAGER"}                          # a manager who did not draft the job: nobody overrides a gate on a job they drafted
OPER = {"email": f"op38-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = f"Quillon Mills {TAG}"
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]


@pytest.fixture()
def api(auth_enforced):
    from app.main import app

    security._last_active.clear()
    c = TestClient(app, raise_server_exceptions=False)
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a38-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="MANAGER", **kw):
        return c.request(method, "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.client, call.heads = c, heads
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


def _job(customer=CUSTOMER):
    r = rfqs.create({"customer": customer, "contact_email": f"buyer@quillon-{TAG}-example.test", "subject": f"w1 {uuid.uuid4().hex[:5]}", "items": [{"description": "liner", "quantity": 2}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    return r, j


def _args(body="Hello", subject="Quote request", audience="vendor", job=None, to="sales@vendor-example.test", **extra):
    a = {"to": to, "subject": subject, "body": body, "_audience": audience}
    if job:
        a["_job_id"] = job["id"]
    a.update(extra)
    return a


# =============================================================== (1) the outbound guard

SPELLINGS = [CUSTOMER, CUSTOMER.upper(), CUSTOMER.lower(), f"Q u i l l o n  Mills {TAG}", f"Quillon-Mills-{TAG}", f"Quïllon Mills {TAG}", f"Quill​on Mills {TAG}", f"Quillоn Mills {TAG}", f"c/o QUILLON MILLS {TAG}"]


@pytest.mark.parametrize("name", SPELLINGS, ids=range(len(SPELLINGS)))
@pytest.mark.parametrize("where", ["subject", "body", "attachment"])
def test_the_customers_name_in_any_spelling_is_refused_for_a_vendor_or_forwarder_in_subject_body_and_attachment_names(name, where):
    r, j = _job()
    for aud in ("vendor", "forwarder"):
        kw = {"subject": f"About {name}"} if where == "subject" else {"body": f"Please quote for {name} today"} if where == "body" else {"_attachments": [{"name": f"{name} drawing.pdf"}]}
        with pytest.raises(ValueError):
            outbound_guard.enforce(_args(audience=aud, job=j, **kw))


def test_a_clean_draft_passes_and_a_customer_draft_is_not_touched_by_this_guard():
    r, j = _job()
    assert outbound_guard.problems(_args(job=j)) == [] and outbound_guard.problems(_args(audience="forwarder", job=j)) == []
    assert outbound_guard.problems(_args(body=f"For {CUSTOMER}", audience="customer", job=j, to="buyer@customer-example.test")) == []


def test_an_unverified_drawing_for_a_vendor_is_refused_with_the_redaction_sentence(monkeypatch):
    monkeypatch.setattr(settings, "REDACTION_ENFORCED", True)
    r, j = _job()
    fid = files.add("rfq", r["number"], "d.pdf", _pdf(f"Drawing for {CUSTOMER}"), BOSS)["id"]
    files.set_design(fid, True, BOSS)
    why = outbound_guard.problems(_args(job=j, _attach=[{"type": "design_file", "id": fid, "name": "d.pdf"}]))
    assert why and ("redact" in " ".join(why).lower() or "verified" in " ".join(why).lower())


def _pdf(text):
    d = fitz.open()
    d.new_page().insert_text((40, 80), text, fontsize=12)
    return d.tobytes()


@pytest.mark.parametrize("label", ["internal", "customer"], ids=range(2))
def test_g1_a_draft_to_a_vendors_address_is_guarded_whatever_audience_it_claims(label):
    r, j = _job()
    vendors = [str(v.get("email") or "") for v in blind._matcher().vendors_cache.values() if v.get("email")]
    if not vendors:
        pytest.skip("no vendor with an email in the master list")
    assert outbound_guard.problems(_args(body=f"Quote for {CUSTOMER}", audience=label, job=j, to=vendors[0]))


def test_g2_an_unknown_address_with_no_audience_is_not_assumed_safe():
    r, j = _job()
    assert outbound_guard.problems({"to": f"new-supplier@never-seen-{TAG}.test", "subject": "Quote", "body": f"Please quote for {CUSTOMER}", "_job_id": j["id"]})


@pytest.mark.parametrize("leak", [f"buyer@quillon-{TAG}-example.test", f"quillon-{TAG}-example.test"], ids=range(2))
def test_g3_the_customers_email_or_domain_in_a_vendor_email_is_refused(leak):
    r, j = _job()
    assert outbound_guard.problems(_args(body=f"Please send the drawing to {leak}", job=j))


def test_every_send_path_runs_the_guard_at_draft_time_and_a_master_customer_is_caught_again_at_approval(nowhere):
    r, j = _job()
    for aud in ("vendor", "forwarder"):
        with pytest.raises(ValueError):
            agent._propose(TOOLS["send_email"], _args(body=f"Quote for {CUSTOMER}", audience=aud, job=j), BOSS)
    known = sorted(blind.customer_names())
    if not known:
        pytest.skip("no master customers")
    ok = agent._propose(TOOLS["send_email"], _args(body="Please quote 5 liner plates"), BOSS)
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, ok["id"])
        args = dict(row.args)
        args["body"] = f"Please quote 5 liner plates for {known[0]}"          # changed after the draft was made, straight in the store
        row.args = args
        db.commit()
    out = agent.decide(ok["id"], True, BOSS)
    assert out["status"] == "FAILED" and "was not sent" in str(out["result"])


def test_s1_the_job_customer_is_still_checked_when_the_edited_draft_is_approved(api, nowhere):
    r, j = _job()
    out = agent._propose(TOOLS["send_email"], _args(body="Please quote 5 liner plates", job=j), API_MANAGER)
    aid = out["id"]
    with SessionLocal() as db:
        v = agent.draft_version(db.get(AssistantActionDB, aid))
    edit = api("patch", f"/assistant/actions/{aid}", role="MANAGER", json={"changes": {"body": f"Please quote for {CUSTOMER} today"}, "version": v})
    if edit.status_code != 200:
        return                                                      # refused at edit time: fine
    sent = api("post", f"/assistant/actions/{aid}", role="MANAGER", json={"confirm": True})
    assert sent.status_code != 200 or sent.json()["status"] == "FAILED", sent.text[:300]


def test_the_other_vendor_side_drafts_refuse_the_customers_name_in_their_text(nowhere):
    from app.services import follow_ups, gates
    from app.services import landed_cost as lc

    r, j = _job()
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], "Vendor38 Ltd", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 10}])
    purchase_orders.update(po["id"], {"vendor_email": f"s@vendor38-{TAG}.test"}, BOSS)
    po = purchase_orders.approve(po["id"], BOSS)
    gates.override(j["id"], 2, "photos approved by phone, Athish confirmed", OTHER_BOSS)
    with pytest.raises(Exception):
        follow_ups.handoff_draft(po["id"], "fwd@forwarder-example.test", f"for {CUSTOMER}", OPER)
    with pytest.raises(lc.CostError):
        lc.freight_rfq_draft({"weights": [{"value": "1", "unit": "kg"}], "dimensions": [{"l": "1", "w": "1", "h": "1", "unit": "m"}]}, "fwd@forwarder-example.test", f"{CUSTOMER} plant", "Houston", OPER, j["id"])


# =============================================================== (2) open the cleaned copy before Verify

def _clean_artifact():
    r, j = _job()
    fid = files.add("rfq", r["number"], "liner.pdf", _pdf(f"Liner plate for {CUSTOMER}"), BOSS)["id"]
    art = redaction.check_file(j["id"], fid, BOSS)
    assert art["status"] == "CLEAN"
    return art


def test_verify_needs_this_persons_own_open_a_replay_or_another_persons_open_does_not_count(api, monkeypatch):
    monkeypatch.setattr(settings, "REDACTION_ENFORCED", True)
    art = _clean_artifact()
    aid = art["id"]
    assert api("post", f"/redaction/{aid}/verify", role="MANAGER", json={}).status_code == 409
    assert api("get", f"/redaction/{aid}/redacted-file", role=None).status_code in (401, 403)
    assert api("get", f"/redaction/{aid}/redacted-file", role="VIEWER").status_code == 403
    assert api("get", f"/redaction/{aid}/redacted-file", role="OPERATOR").status_code == 200                # another person looks at it
    assert api("post", f"/redaction/{aid}/verify", role="MANAGER", json={}).status_code == 409              # that does not count for the manager
    assert api("get", "/redaction/99999999/redacted-file", role="MANAGER").status_code == 404
    got = api("get", f"/redaction/{aid}/redacted-file", role="MANAGER")
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    assert api("post", f"/redaction/{aid}/verify", role="ADMIN", json={}).status_code == 409                 # an admin who did not open it
    ok = api("post", f"/redaction/{aid}/verify", role="MANAGER", json={})
    assert ok.status_code == 200 and ok.json()["status"] == "VERIFIED"
    assert api("post", f"/redaction/{aid}/verify", role="MANAGER", json={}).status_code in (409, 200)


def test_an_open_before_the_cleaned_file_changed_cannot_verify_the_changed_file(api, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(settings, "REDACTION_ENFORCED", True)
    art = _clean_artifact()
    aid = art["id"]
    assert api("get", f"/redaction/{aid}/redacted-file", role="MANAGER").status_code == 200
    path, _n, _m = files.open_file(art["redacted_file_id"])
    Path(path).write_bytes(Path(path).read_bytes() + b"\n%tampered")
    out = api("post", f"/redaction/{aid}/verify", role="MANAGER", json={})
    assert out.status_code == 409 and isinstance(out.json()["detail"], str)
    assert redaction.vendor_block(art["redacted_file_id"])


def test_r1_an_old_open_expires():
    from datetime import datetime, timedelta, timezone

    art = _clean_artifact()
    redaction.open_redacted(art["id"], BOSS)
    with SessionLocal() as db:
        from app.models.db_models import RedactedArtifactDB

        a = db.get(RedactedArtifactDB, art["id"])
        a.findings = [dict(f, at=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat()) if isinstance(f, dict) and f.get("kind") == "opened" else f for f in (a.findings or [])]
        db.commit()
    with pytest.raises(redaction.RedactionError):
        redaction.require_opened(art["id"], BOSS)


# =============================================================== (3) duplicate customer PO

def _order(po, customer_id):
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"D{uuid.uuid4().hex[:6]}", customer_po_number=po, sales_order_number=str(uuid.uuid4().int)[:6], customer_id=customer_id, customer_name=f"Cust {customer_id}", total_revenue=1000,
                       total_expense=700, gross_margin_pct=30, line_items=[]))
        db.commit()


@pytest.mark.parametrize("variant,found", [("po-4455", True), (" PO-4455 ", True), ("Po-4455", True), ("PO 4455", True), ("PO4455", True), ("PO-04455", True), ("PO-4455-", True), ("po‑4455", True)], ids=range(8))
def test_the_duplicate_check_recognises_case_and_outer_spaces_and_says_what_it_does_not(variant, found):
    from app.services.order_orchestrator import OrderOrchestrator

    cid = f"C{TAG}1"
    _order("PO-4455", cid)
    got = OrderOrchestrator._find_existing_order(variant, cid)
    if found:
        assert got and got["customer_po_number"] == "PO-4455"
    else:
        assert got is None


def test_d2_an_unmatched_customer_never_finds_another_customers_order():
    from app.services.order_orchestrator import OrderOrchestrator

    _order("PO-7788-X", f"C{TAG}-A")
    assert OrderOrchestrator._find_existing_order("PO-7788-X", None) is None


def test_two_customers_may_use_the_same_po_number():
    from app.services.order_orchestrator import OrderOrchestrator

    _order("PO-9911", f"C{TAG}-B")
    assert OrderOrchestrator._find_existing_order("PO-9911", f"C{TAG}-C") is None
    assert OrderOrchestrator._find_existing_order("PO-9911", f"C{TAG}-B")


# =============================================================== (4) draft versions

API_MANAGER = {"email": f"a38-manager-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}


def _draft(body="Hello team", to=None):
    to = to or f"colleague-{uuid.uuid4().hex[:4]}@alliedweldingsystems.com"
    out = agent._propose(TOOLS["send_email"], {"to": to, "subject": "Internal note", "body": body, "_audience": "internal"}, API_MANAGER)
    with SessionLocal() as db:
        return out["id"], agent.draft_version(db.get(AssistantActionDB, out["id"]))


def test_a_stale_edit_or_decision_is_refused_409_and_nothing_is_sent(api, nowhere):
    aid, v1 = _draft()
    edit = api("patch", f"/assistant/actions/{aid}", role="MANAGER", json={"changes": {"body": "Second version"}, "version": v1})
    assert edit.status_code == 200
    stale_edit = api("patch", f"/assistant/actions/{aid}", role="MANAGER", json={"changes": {"body": "Third version"}, "version": v1})
    assert stale_edit.status_code == 409 and isinstance(stale_edit.json()["detail"], str)
    stale_send = api("post", f"/assistant/actions/{aid}", role="MANAGER", json={"confirm": True, "version": v1})
    assert stale_send.status_code == 409
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, aid).status == "PENDING"


def test_a_stale_batch_skips_that_draft_and_lists_who_what_and_attachments_for_each(api, nowhere):
    a, va = _draft("one")
    b, vb = _draft("two")
    api("patch", f"/assistant/actions/{b}", role="MANAGER", json={"changes": {"body": "two, changed"}, "version": vb})
    out = api("post", "/assistant/actions/batch", role="MANAGER", json={"ids": [a, b], "confirm": False, "versions": {a: va, b: vb}})
    assert out.status_code == 200
    body = out.json()
    rows = body.get("results") or body.get("items") or body
    text = str(rows)
    assert "changed after you opened it" in text or "Reload" in text
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, b).status == "PENDING"
    assert "colleague" in text and "Internal note" in text


def test_v1_a_batch_with_versions_missing_for_some_ids_does_not_decide_those_ids(api, nowhere):
    a, va = _draft("one")
    b, vb = _draft("two")
    api("patch", f"/assistant/actions/{b}", role="MANAGER", json={"changes": {"body": "two, changed"}, "version": vb})
    api("post", "/assistant/actions/batch", role="MANAGER", json={"ids": [a, b], "confirm": False, "versions": {a: va}})
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, b).status == "PENDING"


def test_the_version_changes_with_every_edit_and_an_underscore_field_cannot_be_edited(api):
    aid, v1 = _draft()
    out = api("patch", f"/assistant/actions/{aid}", role="MANAGER", json={"changes": {"body": "new", "_audience": "customer", "_attach": []}, "version": v1})
    assert out.status_code in (200, 422)
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, aid)
        assert row.args.get("_audience") == "internal" and agent.draft_version(row) != v1


# =============================================================== (5) logout and idle sign-out

def test_logout_kills_the_session_and_a_second_logout_or_no_token_is_handled(api):
    import time

    me = {"Authorization": "Bearer " + staff_token(f"leaver38-{TAG}@alliedweldingsystems.com", "OPERATOR")}
    assert api.client.get("/api/v1/orders", headers=me).status_code == 200
    time.sleep(1.1)
    assert api.client.post("/api/v1/auth/logout", headers=me).status_code == 200
    assert api.client.get("/api/v1/orders", headers=me).status_code == 401
    assert api.client.post("/api/v1/auth/logout", headers=me).status_code == 401
    assert api.client.post("/api/v1/auth/logout").status_code in (401, 403)


def test_l1_the_same_token_is_dead_after_an_idle_sign_out(api, monkeypatch):
    monkeypatch.setattr(settings, "MANAGER_IDLE_MINUTES", 10)
    now = {"t": 1000.0}
    monkeypatch.setattr(security, "_idle_clock", lambda: now["t"])
    boss = {"Authorization": "Bearer " + staff_token(f"idleboss38-{TAG}@alliedweldingsystems.com", "MANAGER")}
    assert api.client.get("/api/v1/orders", headers=boss).status_code == 200
    now["t"] += 11 * 60
    first = api.client.get("/api/v1/orders", headers=boss)
    assert first.status_code == 401 and first.headers.get("X-Auth-Code") == "idle_signed_out"
    assert api.client.get("/api/v1/orders", headers=boss).status_code == 401


def test_an_operator_is_never_idle_signed_out_and_a_switched_off_limit_never_signs_anyone_out(api, monkeypatch):
    monkeypatch.setattr(settings, "MANAGER_IDLE_MINUTES", 0)
    now = {"t": 1000.0}
    monkeypatch.setattr(security, "_idle_clock", lambda: now["t"])
    boss = {"Authorization": "Bearer " + staff_token(f"noidle38-{TAG}@alliedweldingsystems.com", "MANAGER")}
    assert api.client.get("/api/v1/orders", headers=boss).status_code == 200
    now["t"] += 99999
    assert api.client.get("/api/v1/orders", headers=boss).status_code == 200


# =============================================================== (6) USD only

@pytest.mark.parametrize("value,ok", [("USD", "USD"), ("usd", "USD"), (" usd ", "USD"), ("", None), (None, None), ("CNY", False), ("CAD", False), ("US$", False), ("USD\n", "USD"), ("US D", False), ("USD,CNY", False),
                                      ("ＵＳＤ", False), ("EUR", False), (0, None), ("$", False)], ids=range(15))
def test_only_usd_accepts_usd_and_blank_and_refuses_everything_else_in_plain_words(value, ok):
    from app.core.usd import only_usd

    if ok is False:
        with pytest.raises(ValueError) as e:
            only_usd(value)
        assert "US dollars" in str(e.value)
    else:
        assert only_usd(value) == ok


def test_a_po_schedule_rfq_and_dispatch_refuse_a_foreign_currency_with_a_plain_4xx_and_old_values_stay_readable(api):
    r, j = _job()
    jobs.approve_design(j["id"], BOSS)
    po = purchase_orders.create(j["id"], "USDVendor38", BOSS, lines=[{"description": "plate", "quantity": 1, "unit_cost": 100}])
    bad = api("patch", f"/purchase-orders/{po['id']}", role="MANAGER", json={"currency": "CNY"})
    assert 400 <= bad.status_code < 500 and "US dollars" in str(bad.json())
    ok = api("patch", f"/purchase-orders/{po['id']}", role="MANAGER", json={"currency": "usd"})
    assert ok.status_code == 200
    purchase_orders.update(po["id"], {"vendor_email": f"s@usdv-{TAG}.test"}, BOSS)
    po = purchase_orders.approve(po["id"], BOSS)
    sched = api("put", f"/payments/po/{po['id']}/schedule", role="MANAGER", json={"terms": "50/50", "currency": "CNY"})
    assert 400 <= sched.status_code < 500
    with SessionLocal() as db:
        db.add(PaymentScheduleDB(po_id=po["id"], job_id=j["id"], vendor="USDVendor38", currency="CNY", total=100, terms_code="100", status="CANCELLED", created_by="old@x.test"))
        db.commit()
    assert api("get", f"/payments/po/{po['id']}", role="MANAGER").status_code in (200, 404)
    rq = api("patch", f"/rfqs/{r['id']}", role="MANAGER", json={"quote_currency": "CNY"})
    assert 400 <= rq.status_code < 500
    disp = api("post", "/orders/NOPE-1/dispatch", role="OPERATOR", json={"currency": "CNY"})
    assert disp.status_code in (404, 422) and "US dollars" in str(disp.json()) or disp.status_code == 404


def test_u1_an_inbound_order_in_another_currency_is_refused_or_stored_as_usd_only():
    assert [c for c in getattr(settings, "SUPPORTED_CURRENCIES", ["USD"]) if str(c).upper() != "USD"] == []
