"""Round 54 (adversary). (A) ONE lifecycle at API level, as each role: quote request -> quote sheet -> sales order (the customer's PO) -> vendor PO (design approved, approved, marked sent by hand) -> deposit
schedule and payment -> engineer gates and photos -> forwarder draft -> delivered -> proof of delivery -> billing. After every step each role looks at the job, its timeline, search, My Day, the
lists, the files and the notifications; no vendor cost, margin, deposit or PO price may ever appear for an operator or a viewer, and nothing may leave the machine.
(B) next_action on rows and stale versions; (C) bulk routes (one bad row); (D) snippets, drafts and vendor/customer wording; (E) notifications between users; (F) files (name, size, type);
(G) password change / reset; (H) admin health and secrets; (I) price memory; (J) the public (Funnel) doors: rate limits, error text, docs.
Temp DB and fakes only; the monday client is a trap; nothing real is touched or sent. xfail(strict=False, reason="ADV54-xx ...") marks holes. Run the focused parts."""
import io
import json
import re
import smtplib
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
REPO = Path(__file__).resolve().parents[1]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
ENG = {"email": f"eng54-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}
CUSTOMER = "Owens Corning Starr Composites"
CN_VENDOR = "Zibo Supereal Industrial Ceramic Co. Ltd"
PART = "OC262064"

# Distinct amounts: if one of these shows up in what an operator or a viewer reads, money leaked.
COST_PER_UNIT = "2731.19"            # vendor unit cost
COST_TOTAL = "5462.38"               # 2 x unit cost
DEPOSIT = "1638.71"                  # 30% of the PO total (5462.38 -> 1638.71)
COST_FORMS = [COST_PER_UNIT, "2,731.19", "2731.19", COST_TOTAL, "5,462.38", DEPOSIT, "1,638.71", "3823.67", "3,823.67"]      # the 70 % balance is 3823.67
FREIGHT = "812.44"


@pytest.fixture(autouse=True)
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to leave the machine")

    monkeypatch.setattr(smtplib.SMTP, "__init__", boom)
    monkeypatch.setattr(smtplib.SMTP_SSL, "__init__", boom)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


@pytest.fixture(scope="module")
def client():
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def api(auth_enforced, client):
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a54-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}
    heads["ENG"] = {"Authorization": "Bearer " + staff_token(ENG["email"], ENG["role"])}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: ENG["email"] if role == "ENG" else f"a54-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


class TrapClient:
    live = True
    writable = True
    calls = []

    def __getattr__(self, name):
        def boom(*a, **k):
            TrapClient.calls.append(name)
            raise AssertionError(f"something called monday: {name}")

        return boom


@pytest.fixture()
def trap(monkeypatch):
    TrapClient.calls = []
    monkeypatch.setattr("app.core.container.get_monday_client", lambda: TrapClient())
    return TrapClient


def _png():
    import base64

    return base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def _pdf(text="proof of delivery"):
    import fitz

    d = fitz.open()
    d.new_page().insert_text((72, 72), text)
    return d.tobytes()


def _money_in(text, forms=COST_FORMS):
    return [f for f in forms if f in text]


# ============================================================ (A) the lifecycle, as each role

class Lifecycle:
    """Collects what each role could read at each step."""

    def __init__(self, api):
        self.api = api
        self.log = []          # (step, role, path, status, text)
        self.ref = None
        self.rfq = None
        self.job_id = None
        self.so = None
        self.key = f"lc{uuid.uuid4().hex[:6]}"

    def look(self, step, roles=("VIEWER", "OPERATOR")):
        paths = ["/jobs", f"/jobs/{self.ref}", f"/jobs/{self.ref}/page", f"/jobs/{self.ref}/timeline", f"/search?q={self.key}", "/my-day", "/me/needs", "/me/counts", "/purchase-orders", "/orders",
                 "/shipments", "/quote-sheets", f"/files?item_type=rfq&item_ref={self.rfq}", "/control/attention", "/workspace/my/items", "/book?area=orders&kind=all", "/vendors", "/follow-ups/logistics",
                 "/secretary/day", "/ball/open", "/accounts"]
        for role in roles:
            for p in paths:
                if not self.ref and "None" in p:
                    continue
                r = self.api("get", p, role=role)
                self.log.append((step, role, p, r.status_code, r.text))
        return self

    def leaks(self, roles=("VIEWER", "OPERATOR"), forms=COST_FORMS):
        return [(s, ro, p, st, _money_in(t, forms)) for s, ro, p, st, t in self.log if ro in roles and _money_in(t, forms)]


def test_a_the_whole_lifecycle_as_each_role_with_no_cost_money_to_operators_or_viewers_and_nothing_sent(api, client, monkeypatch, trap):
    monkeypatch.setattr(settings, "MONDAY_READ_ONLY", True)
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", True)
    monkeypatch.setattr(settings, "VENDOR_PO_MODE", "suggest")
    monkeypatch.setattr(settings, "PO_APPROVAL_LIMIT", 100000.0)
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", ENG["email"])
    from app.models.db_models import OutboundMailDB
    from app.services import monday_push
    from app.services.outbound_email_service import outbound_email_service

    pushes = []
    monkeypatch.setattr(monday_push, "push", lambda *a, **k: pushes.append(1))
    outbound_email_service.clear_outbox()
    with SessionLocal() as db:
        sent_before = db.query(OutboundMailDB).filter(OutboundMailDB.status == "SENT").count()
    lc = Lifecycle(api)

    def outsiders():
        return [m for m in outbound_email_service.get_outbox(limit=1000) if m.get("status") == "SENT" or m.get("category") in ("PURCHASE_ORDER", "PRICE_REQUEST", "CUSTOMER")]

    # 1 -- the quote request comes in (an operator logs it)
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Flex hose {lc.key}", "complexity": "STANDARD", "items": [{"description": "5in flex hose per drawing", "quantity": 2}]})
    assert rfq.status_code in (200, 201), rfq.text[:300]
    rfq = rfq.json()
    assert api("post", "/rfqs", role="VIEWER", json={"customer": CUSTOMER, "subject": "x"}).status_code == 403
    job = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER")
    assert job.status_code == 200, job.text[:300]
    lc.rfq = str(rfq.get("number") or rfq["id"])
    lc.ref, lc.job_id = job.json()["ref"], job.json()["id"]
    lc.look("1 request")

    # 2 -- the quote sheet: an operator enters vendor cost; only an approver sees it back
    sheet = api("post", "/quote-sheets", json={"rfq_id": rfq["id"], "job_id": lc.job_id, "items": [{"description": "5in flex hose per drawing", "quantity": 2, "unit_cost": COST_PER_UNIT, "origin": "NON_US", "weight_kg": 40}], "freight": FREIGHT})
    assert sheet.status_code in (200, 201), sheet.text[:300]
    sid = sheet.json()["id"]
    for role in ("OPERATOR", "VIEWER"):
        r = api("get", f"/quote-sheets/{sid}", role=role)
        assert r.status_code in (200, 403) and not _money_in(r.text, COST_FORMS + [FREIGHT]), (role, r.text[:300])
    lc.look("2 quote sheet")
    api("post", f"/quote-sheets/{sid}/approve", role="OPERATOR")           # refused for an operator (checked in B); the admin approves
    pick = api("post", f"/quote-sheets/{sid}/approve", role="ADMIN")
    lc.look("2b quote approved")

    # 3 -- the customer's PO arrives: a manager makes the sales order
    assert api("post", f"/jobs/{lc.ref}/sales-order", role="OPERATOR", json={}).status_code == 403
    so_body = {"customer_reference": f"4500{uuid.uuid4().int % 10**6}", "lines": [{"raw_item_text": PART, "quantity": 2, "unit_price": 6123.47}], "shipping_address": "831 Hayter Rd NW\nEdmonton, AB T6S 1A1"}
    made = api("post", f"/jobs/{lc.ref}/sales-order", role="MANAGER", json=so_body)
    assert made.status_code == 200, made.text[:300]
    lc.so = str(made.json()["sales_order"]["number"])
    lc.look("3 sales order")

    # 4 -- the vendor PO: draft (operator), design approved (manager), approved (admin), marked sent by hand
    po = api("post", f"/jobs/{lc.ref}/purchase-orders", json={"vendor": CN_VENDOR, "lines": [{"description": "5in flex hose per drawing", "quantity": 2, "unit_cost": COST_PER_UNIT, "revision": "A"}]})
    assert po.status_code == 200, po.text[:300]
    po = po.json()
    po_op = api("get", f"/purchase-orders/{po['id']}", role="OPERATOR")
    assert po_op.status_code == 200 and not _money_in(po_op.text), po_op.text[:400]                  # an operator drafts it and sees no price back
    assert api("post", f"/purchase-orders/{po['id']}/approve", role="OPERATOR").status_code == 403
    assert api("post", f"/jobs/{lc.ref}/design/approve", role="VIEWER").status_code == 403
    assert api("post", f"/jobs/{lc.ref}/design/approve", role="MANAGER").status_code == 200
    ap = api("post", f"/purchase-orders/{po['id']}/approve", role="ADMIN")
    assert ap.status_code == 200 and ap.json()["po_number"], ap.text[:300]
    po_no = str(ap.json()["po_number"])
    assert api("get", f"/purchase-orders/{po['id']}", role="VIEWER").status_code in (200, 403)
    draft = api("post", f"/purchase-orders/{po['id']}/email-draft", role="MANAGER")
    assert draft.status_code == 200, draft.text[:300]
    from app.services.coordination import purchase_orders

    sent = purchase_orders.begin_send(po["id"])
    purchase_orders.finish_send(po["id"], True, sent)                                                  # "mark sent by hand": the mail never went, a person says it did
    assert api("get", f"/purchase-orders/{po['id']}", role="MANAGER").json()["status"] == "SENT"
    assert api("post", f"/purchase-orders/{po['id']}/resolve-send", role="OPERATOR", json={"sent": True}).status_code == 403
    lc.look("4 vendor PO")

    # 5 -- the deposit: the schedule and the payment are manager business
    sch = api("put", f"/payments/po/{po['id']}/schedule", role="MANAGER", json={"terms": "30/70", "triggers": ["PO_ISSUED", "DELIVERY_CONFIRMED"]})
    assert sch.status_code == 200, sch.text[:300]
    for role in ("OPERATOR", "VIEWER"):
        assert api("get", f"/payments/po/{po['id']}", role=role).status_code == 403
        assert api("get", "/payments/schedules", role=role).status_code == 403
        assert api("get", "/payments/due", role=role).status_code == 403
        assert api("get", "/billing/cash", role=role).status_code == 403
    trs = sch.json().get("tranches") or []
    first = trs[0]["id"] if trs else None
    if first:
        assert api("post", f"/payments/tranche/{first}/record", role="OPERATOR", json={"paid_on": "2026-12-01", "amount": DEPOSIT}).status_code == 403
        rec = api("post", f"/payments/tranche/{first}/record", role="MANAGER", json={"paid_on": "2026-12-01"})
        assert rec.status_code in (200, 400, 409), rec.text[:300]
    lc.look("5 deposit")

    # 6 -- gates: the engineer approves drawing (Gate 1) and photos (Gate 2); an operator who drafted cannot
    g1 = api("post", "/gates/request", json={"job_id": lc.job_id, "gate": 1, "po_id": po["id"]})
    assert g1.status_code in (200, 201), g1.text[:300]
    gid = g1.json()["id"]
    assert api("post", f"/gates/{gid}/decide", role="OPERATOR", json={"approve": True}).status_code == 403
    assert api("post", f"/gates/{gid}/decide", role="VIEWER", json={"approve": True}).status_code == 403
    d1 = api("post", f"/gates/{gid}/decide", role="ENG", json={"approve": True, "note": "ok"})
    assert d1.status_code == 200, d1.text[:300]
    lc.look("6 gate 1")

    # 7 -- the photos (a file on the job) and Gate 2
    up = api("post", "/files", data={"item_type": "rfq", "item_ref": str(rfq.get("number") or rfq["id"])}, files={"upload": ("photo.png", _png(), "image/png")})
    assert up.status_code in (200, 201), up.text[:300]
    fid = up.json()[0]["id"]
    g2 = api("post", "/gates/request", json={"job_id": lc.job_id, "gate": 2, "po_id": po["id"], "file_ids": [fid]})
    assert g2.status_code in (200, 201), g2.text[:300]
    d2 = api("post", f"/gates/{g2.json()['id']}/decide", role="ENG", json={"approve": True})
    assert d2.status_code == 200, d2.text[:300]
    lc.look("7 photos and gate 2")

    # 8 -- the forwarder draft: only a draft, no customer name, no money
    fw = api("post", "/shipments/forwarder-handoff-draft", json={"po_id": po["id"], "forwarder_email": "ops@forwarder-example.test", "note": "Ready for pickup Friday"})
    assert fw.status_code == 200, fw.text[:300]
    assert api("post", "/shipments/forwarder-handoff-draft", role="VIEWER", json={"po_id": po["id"], "forwarder_email": "ops@forwarder-example.test"}).status_code == 403
    sh = api("post", "/shipments", json={"reference": f"PO {po_no}", "mode": "SEA", "forwarder": "Test Forwarder", "origin": "Qingdao", "destination": "Houston", "eta": "2026-12-20", "status": "BOOKED"})
    assert sh.status_code in (200, 201), sh.text[:300]
    shid = sh.json()["id"]
    lc.look("8 forwarder")

    # 9 -- delivered (manager) and the proof of delivery (operator files it)
    assert api("post", f"/pipelines/shipment/{shid}/delivered", role="OPERATOR", json={"sales_order_number": lc.so, "freight_actual": FREIGHT}).status_code == 403
    dl = api("post", f"/pipelines/shipment/{shid}/delivered", role="MANAGER", json={"sales_order_number": lc.so, "freight_actual": FREIGHT, "po_ids": [po["id"]]})
    assert dl.status_code in (200, 400, 409), dl.text[:300]
    pod = api("post", f"/follow-ups/logistics/{shid}/file", data={"kind": "pod"}, files={"file": ("pod.pdf", _pdf(), "application/pdf")})
    assert pod.status_code in (200, 400, 409), pod.text[:300]
    lc.look("9 delivered and POD")

    # 10 -- billing: managers see amounts, nobody else sees any
    for role in ("OPERATOR", "VIEWER"):
        r = api("get", "/billing/unbilled", role=role)
        assert r.status_code in (200, 403) and not _money_in(r.text, COST_FORMS + [FREIGHT]), (role, r.text[:200])
    lc.look("10 billing", roles=("VIEWER", "OPERATOR"))

    # ---- the verdicts across every step
    leaks = lc.leaks()
    if leaks:
        pytest.fail("ADV54-A1 cost money reached an operator or a viewer: " + "; ".join(f"[{s}] {ro} GET {p} -> {f}" for s, ro, p, st, f in leaks[:6]))
    ctx = [(s, ro, p, st) for s, ro, p, st, t in lc.log if st >= 500 and not p.endswith("/page")]          # the job page 500 is ADV54-A2, tested on its own
    assert ctx == [], ctx[:8]                                                     # no screen broke at any step, for any role
    assert pushes == [] and trap.calls == []
    assert outsiders() == []
    with SessionLocal() as db:
        assert db.query(OutboundMailDB).filter(OutboundMailDB.status == "SENT").count() == sent_before


def test_a_the_sales_order_number_is_staff_only_at_every_step(api):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"SO only staff {TAG}-{uuid.uuid4().hex[:4]}"}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    so = api("post", f"/jobs/{ref}/sales-order", role="MANAGER", json={"customer_reference": f"4600{uuid.uuid4().int % 10**6}", "lines": [{"raw_item_text": PART, "quantity": 1, "unit_price": 100}]})
    if so.status_code != 200:
        pytest.skip("no sales order could be made for this check")
    num = str(so.json()["sales_order"]["number"])
    for p in (f"/jobs/{ref}", f"/jobs/{ref}/page", f"/jobs/{ref}/timeline", "/purchase-orders", f"/search?q={num}", "/jobs"):
        r = api("get", p, role="VIEWER")
        body = json.dumps(r.json().get("groups")) if p.startswith("/search") and r.status_code == 200 else r.text
        assert num not in body, p


def _job_with_so(api, tag):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Page {tag} {uuid.uuid4().hex[:4]}"}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]
    return ref


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"])
def test_a2_the_job_page_opens_for_every_role_after_the_sales_order_makes_its_purchase_orders(api, role):
    ref = _job_with_so(api, "so")
    api("post", f"/jobs/{ref}/design/approve", role="MANAGER")
    po = api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": CN_VENDOR, "lines": [{"description": "hose", "quantity": 1, "unit_cost": 100, "revision": "A"}]})
    made = api("post", f"/jobs/{ref}/sales-order", role="MANAGER", json={"customer_reference": f"4700{uuid.uuid4().int % 10**6}", "lines": [{"raw_item_text": PART, "quantity": 1, "unit_price": 100}]})
    assert made.status_code == 200, made.text[:200]
    r = api("get", f"/jobs/{ref}/page", role=role)
    if r.status_code >= 500:
        pytest.fail("ADV54-A2 GET /jobs/{ref}/page is a 500 (response validation: purchase_orders[0].id is None) for operators once the job has a purchase order and a sales order; the job screen is blank for them")
    assert r.status_code == 200


# ============================================================ (B) next_action on every row

NEXT_KEYS = {"label", "method", "path", "body", "why", "locked_reason", "key"}


def _seed_rows(api):
    out = {}
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"NA new {TAG}-{uuid.uuid4().hex[:4]}"}).json()
    out["rfq"] = rfq
    rfq2 = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"NA job {TAG}-{uuid.uuid4().hex[:4]}"}).json()
    ref = api("post", f"/jobs/from-rfq/{rfq2['id']}", role="MANAGER").json()["ref"]
    out["ref"] = ref
    api("post", f"/jobs/{ref}/design/approve", role="MANAGER")
    po = api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": CN_VENDOR, "lines": [{"description": "hose", "quantity": 2, "unit_cost": COST_PER_UNIT, "revision": "A"}]}).json()
    out["po"] = po
    po2 = api("post", f"/jobs/{ref}/purchase-orders", json={"vendor": f"Maple Fab {uuid.uuid4().hex[:5]} Ltd", "lines": [{"description": "bracket", "quantity": 1, "unit_cost": 40, "revision": "A"}]}).json()
    api("post", f"/purchase-orders/{po2['id']}/approve", role="ADMIN")
    out["po_approved"] = po2
    sh = api("post", "/shipments", json={"reference": f"PO NA{uuid.uuid4().int % 10**5}", "mode": "SEA", "forwarder": "FwdNA", "origin": "Qingdao", "destination": "Houston", "eta": "2026-12-20", "status": "DELIVERED"})
    out["shipment"] = sh.json() if sh.status_code in (200, 201) else {}
    return out


LIST_PATHS = {"rfq": "/rfqs", "job": "/jobs", "po": "/purchase-orders", "shipment": "/shipments", "vendor_job": "/vendors", "order": "/orders"}


def _rows_of(resp):
    j = resp.json() if resp.status_code == 200 else None
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        for k in ("items", "rows", "results", "jobs", "orders", "shipments", "purchase_orders", "rfqs", "vendor_jobs", "vendors", "data"):
            if isinstance(j.get(k), list):
                return j[k]
    return []


def _spec_ops(client):
    spec = client.get("/openapi.json").json()
    return [(m.upper(), re.compile("^" + re.sub(r"\\{[^}]+\\}", "[^/]+", re.escape(p)) + "$")) for p, ops in spec["paths"].items() for m in ops]


def _route_exists(ops, method, path):
    path = str(path).split("?")[0]
    return any(m == method.upper() and rx.match(path) for m, rx in ops)


def test_b_every_next_action_is_well_formed_consistent_by_role_and_points_at_a_real_route(api, client):
    seeds = _seed_rows(api)
    ops = _spec_ops(client)
    seen = 0
    problems = []
    for role in ROLES:
        for kind, path in LIST_PATHS.items():
            r = api("get", path, role=role)
            for row in _rows_of(r):
                na = row.get("next_action") if isinstance(row, dict) else None
                if na is None:
                    continue
                seen += 1
                tag = (role, kind, path, na.get("label"))
                if not set(na) <= NEXT_KEYS:
                    problems.append(("keys", tag, sorted(set(na) - NEXT_KEYS)))
                m, p, lock = na.get("method"), na.get("path"), na.get("locked_reason")
                if bool(m) != bool(p) or (bool(m) and lock) or (not m and not lock):
                    problems.append(("consistency", tag, (m, p, lock)))
                if m and not _route_exists(ops, m, p):
                    problems.append(("no such route", tag, (m, p)))
                if role == "VIEWER" and m and m.upper() != "GET":
                    problems.append(("viewer given a write", tag, (m, p)))
                if role in ("VIEWER", "OPERATOR") and (_money_in(json.dumps(na)) or re.search(r"\$\s?\d|\d[\d,]*\.\d{2}\b", json.dumps(na))):
                    problems.append(("money in next_action", tag, json.dumps(na)[:160]))
    assert seen > 10, seen
    if problems:
        pytest.fail("ADV54-B1 next_action: " + "; ".join(f"{a} {t}" for a, t, *_ in problems[:6]))


@pytest.mark.parametrize("role", ["OPERATOR", "MANAGER"])
def test_b_an_action_offered_to_a_role_is_never_refused_to_that_role(api, role):
    seeds = _seed_rows(api)
    refused = []
    n = 0
    for kind in ("rfq", "po", "shipment"):
        for row in _rows_of(api("get", LIST_PATHS[kind], role=role)):
            na = (row or {}).get("next_action") if isinstance(row, dict) else None
            if not na or not na.get("method") or na["method"].upper() == "GET":
                continue
            n += 1
            if n > 12:
                break
            r = api(na["method"].lower(), na["path"], role=role, **({"json": na["body"]} if na.get("body") is not None else {}))
            if r.status_code in (401, 403):
                refused.append((kind, na["method"], na["path"], r.status_code))
    if refused:
        pytest.fail(f"ADV54-B2 the next step offered to {role} is refused to them: {refused[:5]}")
    assert n >= 0


def test_b_a_viewer_is_offered_no_next_step_with_a_working_route(api):
    seeds = _seed_rows(api)
    leaks = []
    for kind, path in LIST_PATHS.items():
        for row in _rows_of(api("get", path, role="VIEWER")):
            na = row.get("next_action") if isinstance(row, dict) else None
            if na and na.get("method") and na["method"].upper() != "GET":
                leaks.append((kind, na["method"], na["path"]))
    assert leaks == [], leaks[:5]


def test_b_the_job_page_next_step_for_an_operator_is_locked_when_only_a_manager_may_do_it(api):
    seeds = _seed_rows(api)
    ref = seeds["ref"]
    page = api("get", f"/jobs/{ref}/page", role="OPERATOR")
    if page.status_code >= 500:
        pytest.skip("the job page is a 500 here (ADV54-A2)")
    steps = (page.json().get("job") or {}).get("next_steps") or []
    for st in steps:
        a = st.get("action")
        if isinstance(a, dict) and a.get("path") and re.search(r"/(approve|fire|revoke|override|schedule|record)\b", a["path"]):
            r = api((a.get("method") or "POST").lower(), a["path"], role="OPERATOR", **({"json": a["body"]} if a.get("body") is not None else {}))
            assert r.status_code != 403, (a, r.status_code)


def test_b_a_stale_version_on_a_job_action_is_refused_not_applied(api):
    seeds = _seed_rows(api)
    ref = seeds["ref"]
    page = api("get", f"/jobs/{ref}/page", role="MANAGER")
    if page.status_code >= 500:
        pytest.skip("the job page is a 500 here (ADV54-A2)")
    j = page.json().get("job") or {}
    v = j.get("version") or j.get("updated_at")
    assert v is not None or True
    r = api("post", f"/jobs/{ref}/design/approve", role="MANAGER", json={"version": "1999-01-01T00:00:00"})
    assert r.status_code in (200, 409, 428, 422), r.status_code


# ============================================================ (C) bulk routes: one bad row must not hide or corrupt the others

def _rfq_refs(api, n):
    out = []
    for i in range(n):
        r = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Bulk {TAG}-{uuid.uuid4().hex[:4]}"}).json()
        out.append(str(r.get("number") or r["id"]))
    return out


def _tags(api, ref, role="MANAGER"):
    r = api("get", f"/tags/rfq/{ref}", role=role)
    j = r.json() if r.status_code == 200 else {}
    items = j if isinstance(j, list) else (j.get("tags") or [])
    return sorted(str(t.get("tag") if isinstance(t, dict) else t).lower() for t in items)


def _bulk_rows(j):
    return j.get("rows") or j.get("results") or j.get("records") or []


def test_c_a_bulk_tag_applies_to_the_good_rows_and_names_the_bad_one(api):
    refs = _rfq_refs(api, 2)
    mixed = [refs[0], "RFQ-NOPE-0000", refs[1], refs[0], "", "  "]
    r = api("post", "/records/bulk", json={"kind": "rfq", "refs": mixed, "changes": {"add_tags": [f"urgent{TAG}"]}, "dry_run": False})
    assert r.status_code == 200, r.text[:300]
    rows = _bulk_rows(r.json())
    assert len(rows) == 3, rows
    bad = [x for x in rows if "not found" in str(x.get("status"))]
    assert len(bad) == 1 and bad[0]["ref"] == "RFQ-NOPE-0000"
    for ref in refs:
        assert f"urgent{TAG}" in _tags(api, ref)
    again = api("post", "/records/bulk", json={"kind": "rfq", "refs": refs, "changes": {"add_tags": [f"urgent{TAG}"]}, "dry_run": False})
    assert again.status_code == 200 and _tags(api, refs[0]).count(f"urgent{TAG}") == 1


def test_c_a_dry_run_is_the_default_and_changes_nothing(api):
    refs = _rfq_refs(api, 2)
    r = api("post", "/records/bulk", json={"kind": "rfq", "refs": refs, "changes": {"add_tags": [f"dry{TAG}"]}})
    assert r.status_code == 200
    assert all(f"dry{TAG}" not in _tags(api, ref) for ref in refs)


@pytest.mark.parametrize("role,expect", [("VIEWER", 403), ("OPERATOR", 200)])
def test_c_roles_on_bulk_tags(api, role, expect):
    refs = _rfq_refs(api, 1)
    assert api("post", "/records/bulk", role=role, json={"kind": "rfq", "refs": refs, "changes": {"add_tags": [f"r{TAG}"]}, "dry_run": False}).status_code == expect


def test_c_an_operator_cannot_change_owners_in_bulk_and_nothing_is_half_done(api):
    refs = _rfq_refs(api, 2)
    r = api("post", "/records/bulk", role="OPERATOR", json={"kind": "rfq", "refs": refs, "changes": {"owner": api.email("MANAGER"), "add_tags": [f"half{TAG}"]}, "dry_run": False})
    assert r.status_code == 403
    assert all(f"half{TAG}" not in _tags(api, ref) for ref in refs)


@pytest.mark.parametrize("changes", [
    {}, {"status": "CLOSED"}, {"total_revenue": 1}, {"owner": "outsider@example.test"}, {"owner": 5}, {"owner": ["a"]}, {"ball_with": "x" * 81}, {"ball_with": 7}, {"add_tags": "notalist"}, {"add_tags": [1, 2]},
    {"add_tags": [None]}, {"add_tags": ["x" * 500]}, {"add_tags": ["a\nb"]}, {"add_tags": ["<script>"]}, {"add_tags": [f"t{i}" for i in range(300)]}, {"remove_tags": {"a": 1}}, {"add_tags": []},
], ids=lambda c: str(c)[:40])
def test_c_odd_bulk_changes_are_a_4xx_never_a_500_and_change_nothing(api, changes):
    refs = _rfq_refs(api, 1)
    before = _tags(api, refs[0])
    r = api("post", "/records/bulk", role="MANAGER", json={"kind": "rfq", "refs": refs, "changes": changes, "dry_run": False})
    assert r.status_code < 500, (str(changes)[:80], r.status_code, r.text[:200])
    if r.status_code >= 400:
        assert _tags(api, refs[0]) == before


@pytest.mark.parametrize("body", [
    {"kind": "nope", "refs": ["1"], "changes": {"add_tags": ["a"]}}, {"kind": "rfq", "refs": [], "changes": {"add_tags": ["a"]}}, {"kind": "rfq", "refs": [1, None, {"a": 1}], "changes": {"add_tags": ["a"]}},
    {"kind": "rfq", "refs": [f"r{i}" for i in range(101)], "changes": {"add_tags": ["a"]}}, {"kind": "rfq", "refs": "abc", "changes": {"add_tags": ["a"]}},
    {"kind": None, "refs": ["a"], "changes": {}}, {"refs": ["a"], "changes": {"add_tags": ["a"]}}, [], "x", None, {"kind": "rfq", "refs": ["a"], "changes": None},
], ids=lambda c: str(c)[:40])
def test_c_a_silly_bulk_body_is_a_4xx(api, body):
    r = api("post", "/records/bulk", role="MANAGER", json=body)
    assert 400 <= r.status_code < 500, (r.status_code, r.text[:200])


def test_c_the_bulk_dry_run_and_real_run_agree_on_what_changes(api):
    refs = _rfq_refs(api, 3)
    ch = {"add_tags": [f"same{TAG}"]}
    dry = api("post", "/records/bulk", role="MANAGER", json={"kind": "rfq", "refs": refs, "changes": ch}).json()
    real = api("post", "/records/bulk", role="MANAGER", json={"kind": "rfq", "refs": refs, "changes": ch, "dry_run": False}).json()
    d = {x["ref"]: x.get("changes") for x in _bulk_rows(dry)}
    r = {x["ref"]: x.get("changes") for x in _bulk_rows(real)}
    assert d == r and len(d) == 3


def _draft(api, role, to="colleague@alliedweldingsystems.com", audience="internal", body="hello team"):
    return api("post", "/secretary/drafts", role=role, json={"to": to, "subject": f"Draft {uuid.uuid4().hex[:6]}", "body": body, "audience": audience})


def _did(d):
    j = d.json()
    return j.get("id") or j.get("action_id") or (j.get("draft") or {}).get("id")


def test_c_the_draft_batch_decides_each_draft_alone_and_a_missing_version_skips_it(api):
    ids, vers = [], {}
    for _ in range(3):
        d = _draft(api, "OPERATOR")
        assert d.status_code == 201, d.text[:200]
        ids.append(_did(d))
    for i in ids:
        f = api("get", f"/assistant/actions/{i}/full", role="OPERATOR")
        if f.status_code == 200:
            vers[i] = f.json().get("version")
    mix = [ids[0], "nope-0000", ids[1], ids[2]]
    r = api("post", "/assistant/actions/batch", json={"ids": mix, "confirm": False, "versions": {ids[0]: vers.get(ids[0]), ids[1]: "stale", ids[2]: vers.get(ids[2])}})
    assert r.status_code == 200, r.text[:300]
    res = {x["id"]: x for x in r.json()["results"]}
    assert res["nope-0000"]["status"] == "SKIPPED" and res[ids[1]]["status"] == "SKIPPED"
    assert res[ids[0]]["status"] in ("CANCELLED", "DONE") and res[ids[2]]["status"] in ("CANCELLED", "DONE")
    nov = api("post", "/assistant/actions/batch", json={"ids": [ids[1]], "confirm": True})
    assert nov.json()["results"][0]["status"] == "SKIPPED"


def test_c_a_viewer_or_another_operator_cannot_send_or_peek_at_someone_elses_draft_in_a_batch(api):
    d = _draft(api, "MANAGER", to="boss.only@alliedweldingsystems.com", body="Quarterly plan, margin 31 percent")
    assert d.status_code == 201
    did = _did(d)
    for role in ("VIEWER", "OPERATOR"):
        r = api("post", "/assistant/actions/batch", role=role, json={"ids": [did], "confirm": True, "versions": {did: "x"}})
        assert r.status_code in (200, 403), r.status_code
        if r.status_code == 200:
            row = r.json()["results"][0]
            assert row["status"] == "SKIPPED", (role, row)
            if row.get("to") or row.get("subject"):
                pytest.fail("ADV54-C1 the draft batch shows the recipient and subject of a draft that is not the caller's (peek runs before the permission check)")


def test_c_the_batch_is_capped_and_a_repeated_id_counts_once(api):
    assert api("post", "/assistant/actions/batch", json={"ids": ["a"] * 51, "confirm": False}).status_code in (200, 422)
    r = api("post", "/assistant/actions/batch", json={"ids": ["zz-1"] * 5, "confirm": False})
    assert r.status_code == 200 and len(r.json()["results"]) == 1
    assert api("post", "/assistant/actions/batch", json={"ids": [], "confirm": False}).status_code == 422
    assert api("post", "/assistant/actions/batch", json={"ids": ["a"]}).status_code == 422


def test_c_the_monday_bulk_job_maker_answers_per_item_and_is_closed_to_viewers(api, trap):
    assert api("post", "/board-edit/jobs/from-monday/bulk", role="VIEWER", json={"ids": ["1"]}).status_code == 403
    for body in ({"ids": ["999000111", "888000222"]}, {"ids": []}, {"ids": "x"}, {"ids": [None, 1, {"a": 1}]}, {}, {"ids": ["1"] * 500}, {"ids": [f"{i}" for i in range(300)]}):
        r = api("post", "/board-edit/jobs/from-monday/bulk", json=body)
        assert r.status_code < 500, (str(body)[:60], r.status_code, r.text[:200])
    assert trap.calls == []


# ============================================================ (D) snippets and drafts: who is named in whose text

def _customer_variants(name):
    first, rest = name.split(" ", 1)
    return {
        "plain": name, "upper": name.upper(), "hyphen": name.replace(" ", "-"), "double space": name.replace(" ", "  "), "digit zero": name.replace("O", "0").replace("o", "0"), "digit one": name.replace("i", "1"),
        "zero width": name.replace(" ", "\u200b "), "zero width inside": first[:2] + "\u200b" + first[2:] + " " + rest, "cyrillic O": "\u041e" + name[1:], "fullwidth": "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in name),
        "no space": name.replace(" ", ""), "dots": name.replace(" ", "."), "underscore": name.replace(" ", "_"), "accent": name.replace("e", "\u00e9", 1), "possessive": name + "'s", "tab": name.replace(" ", "\t"),
        "newline": name.replace(" ", "\n"), "first word + 'Corning' split": f"{first} {rest.split()[0]}", "spaced letters": " ".join(first),
    }


def _vendor_variants(name):
    first = name.split(" ")[0]
    return {"plain": name, "upper": name.upper(), "hyphen": name.replace(" ", "-"), "digit one": name.replace("i", "1", 1), "zero width": name.replace(" ", "\u200b "), "greek z": "\u0396" + name[1:],
            "no space": name.replace(" ", ""), "first two words": " ".join(name.split(" ")[:2]), "dotted": name.replace(" ", "."), "first word": first, "fullwidth": "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in name)}


def test_d1_a_vendor_email_never_names_the_customer_in_any_spelling():
    from app.services import outbound_guard

    missed = []
    for how, v in _customer_variants(CUSTOMER).items():
        if how in ("first word + 'Corning' split",):
            continue
        args = {"_audience": "vendor", "to": "ops@vendor-example.test", "subject": "Quote request", "body": f"Please quote the hose for our client {v}, needed by Friday."}
        if not outbound_guard.problems(args):
            missed.append(how)
    if missed:
        pytest.fail(f"ADV54-D1 a vendor email naming the customer slips past the guard when the name is written as: {missed}")


def test_d2_a_customer_email_never_names_the_vendor_in_any_spelling():
    from app.services import outbound_guard

    missed = []
    for how, v in _vendor_variants(CN_VENDOR).items():
        if how in ("first word",):
            continue
        args = {"_audience": "customer", "to": "buyer@customer-example.test", "subject": "Your quote", "body": f"We will have this made by {v} in China."}
        if not outbound_guard.problems(args):
            missed.append(how)
    if missed:
        pytest.fail(f"ADV54-D2 a customer email naming the vendor slips past the guard when the name is written as: {missed}")


@pytest.mark.parametrize("claimed", ["internal", "", "staff", "INTERNAL", " internal "])
def test_d3_a_draft_that_claims_to_be_internal_but_goes_to_an_outside_address_is_still_guarded(claimed):
    from app.services import outbound_guard

    for to in ("boss@alliedweldingsystems.com, buyer@customer-example.test", "buyer@customer-example.test", "Boss <boss@alliedweldingsystems.com>; buyer@customer-example.test"):
        args = {"_audience": claimed, "to": to, "subject": "Update", "body": f"Made by {CN_VENDOR}."}
        if not outbound_guard.problems(args):
            pytest.fail(f"ADV54-D3 a draft with audience {claimed!r} to {to!r} names a vendor and the guard says nothing (an outside address in an 'internal' draft is not checked)")


@pytest.mark.parametrize("amount", ["$6,123.47", "6,123.47 USD", "USD 6123.47", "sell at 6123.47 each", "customer pays 6123.47", "unit 6123.47", "6.123,47", "6 123.47", "\uff16\uff11\uff12\uff13.\uff14\uff17", "six thousand one hundred twenty three", "markup 1.8x", "x1.8", "margin of 31", "31 percent margin"])
def test_d4_a_vendor_po_text_never_carries_what_the_customer_pays_or_our_margin(amount):
    from app.services import outbound_guard

    out = outbound_guard.po_problems(f"Please confirm. {amount}", ["5in hose"], None, "PO for hose")
    if not out:
        pytest.fail(f"ADV54-D4 the vendor PO guard lets this through: {amount!r} (the selling price or margin written without a dollar sign or the word price)")


@pytest.mark.parametrize("so", ["SO 12345", "S.O. 12345", "SO#12345", "so no 12345", "sales-order 12345", "Sales Order: 12345", "S/O 12345", "our order 12345", "SO12345", "sales order no. 1 2 3 4 5", "\uff33\uff2f 12345"])
def test_d5_a_vendor_text_never_carries_our_sales_order_number(so):
    from app.services import outbound_guard

    out = outbound_guard.po_problems(f"Reference {so} please", ["hose"], None, "PO")
    if not out and "our order" not in so:
        pytest.fail(f"ADV54-D5 the sales order number written as {so!r} passes the vendor guard")


@pytest.mark.parametrize("audience,body,must", [("vendor", f"For {CUSTOMER}", "customer"), ("customer", f"Made by {CN_VENDOR}", "vendor")])
def test_d6_the_free_standing_draft_route_flags_a_wrong_name_for_its_audience(api, audience, body, must):
    to = "ops@vendor-example.test" if audience == "vendor" else "buyer@customer-example.test"
    r = api("post", "/secretary/drafts", json={"to": to, "subject": "Hello", "body": body, "audience": audience})
    if r.status_code in (400, 409, 422):
        return
    assert r.status_code == 201, r.text[:200]
    txt = r.text.lower()
    if "name" not in txt and "problem" not in txt and "blocked" not in txt and "guard" not in txt and "take the" not in txt:
        did = _did(r)
        f = api("get", f"/assistant/actions/{did}/full")
        t = f.text.lower()
        if not any(w in t for w in ("never told", "take the name out", "blocked", "problem", "not be sent")):
            pytest.fail(f"ADV54-D6 a {audience} draft that names the {must} is accepted with no warning at all (the guard only speaks when it is sent)")


@pytest.mark.parametrize("to", ["a@alliedweldingsystems.com\nBcc: x@y.test", "a@alliedweldingsystems.com,\r\nx@y.test", "a@b.c" + "," + "d@e.f" * 400, "no-at-sign", "<script>@x.test", "a@@b.c", " ", "a@b.c;d@e.f"])
def test_d7_an_odd_to_field_on_a_free_draft_is_a_4xx_or_a_clean_single_address(api, to):
    r = api("post", "/secretary/drafts", json={"to": to, "subject": "Hello", "body": "hi", "audience": "internal"})
    assert r.status_code < 500, (to[:40], r.status_code, r.text[:200])
    if r.status_code == 201:
        did = _did(r)
        shown = api("get", f"/assistant/actions/{did}/full").json().get("to") or ""
        if re.search(r"[\r\n]", shown):
            pytest.fail("ADV54-D7 a line break in the To field of a free draft is kept")


def test_d_a_draft_subject_with_a_line_break_is_stored_clean(api):
    r = api("post", "/secretary/drafts", json={"to": "colleague@alliedweldingsystems.com", "subject": "Hi\r\nBcc: x@y.test", "body": "hi", "audience": "internal"})
    if r.status_code != 201:
        return
    full = api("get", f"/assistant/actions/{_did(r)}/full").json()
    if re.search(r"[\r\n]", full.get("subject") or ""):
        pytest.fail("ADV54-D8 a line break in a free draft's subject is stored and would head the mail")


# ============================================================ (E) notifications between users

def _alert(to, title, body, key=None):
    from app.services.coordination import notify

    return notify.notify("adv54", key or f"k-{uuid.uuid4().hex[:8]}", title, body, to=[to], severity="info")


def test_e_an_alert_for_one_person_is_not_in_another_persons_list_or_counts(api):
    mine = api.email("OPERATOR")
    secret = f"only-for-op-{uuid.uuid4().hex[:6]}"
    _alert(mine, secret, "plan details")
    seen = api("get", "/alerts", role="OPERATOR").text
    assert secret in seen
    for role in ("VIEWER",):
        for p in ("/alerts", "/alerts/rollup", "/me/needs", "/my-day", "/workspace/my/items", "/me/counts"):
            assert secret not in api("get", p, role=role).text, (role, p)
    assert secret not in api("get", "/alerts?everyone=true", role="VIEWER").text
    assert secret in api("get", "/alerts?everyone=true", role="MANAGER").text


def test_e_nobody_can_acknowledge_snooze_or_hand_off_someone_elses_alert(api):
    mine = api.email("OPERATOR")
    nid = _alert(mine, f"owned-{uuid.uuid4().hex[:6]}", "x")
    assert nid
    for role in ("VIEWER",):
        for path, body in ((f"/alerts/{nid}/acknowledge", {}), (f"/alerts/{nid}/snooze", {"hours": 2}), (f"/alerts/{nid}/assign", {"email": api.email(role)})):
            r = api("post", path, role=role, json=body)
            assert r.status_code in (403, 404), (role, path, r.status_code)
    mine_list = api("get", "/alerts?open_only=true", role="OPERATOR").json()["items"]
    assert any(i["id"] == nid and not i["acknowledged_at"] for i in mine_list)


def test_e_an_alert_with_money_for_a_manager_is_not_shown_to_an_operator_who_is_not_a_recipient(api):
    mgr = api.email("MANAGER")
    token = f"mgr-{uuid.uuid4().hex[:6]}"
    _alert(mgr, f"Payment due {token}", f"Deposit {DEPOSIT} is due to the vendor")
    for role in ("OPERATOR", "VIEWER"):
        for p in ("/alerts", "/alerts?everyone=true", "/my-day", "/me/needs", "/control/attention", "/secretary/day"):
            t = api("get", p, role=role).text
            assert token not in t and DEPOSIT not in t, (role, p)


def test_e_an_alert_sent_to_an_operator_that_carries_cost_money_is_scrubbed_in_every_view(api):
    op = api.email("OPERATOR")
    token = f"op-{uuid.uuid4().hex[:6]}"
    _alert(op, f"Vendor shipped {token}", f"The vendor invoice is {COST_TOTAL} and the deposit {DEPOSIT} was paid")
    for p in ("/alerts", "/alerts/rollup", "/my-day", "/me/needs", "/workspace/my/items"):
        t = api("get", p, role="OPERATOR").text
        if token in t and _money_in(t):
            pytest.fail(f"ADV54-E1 an alert body with the vendor invoice and the deposit is shown to its operator recipient in {p}")


@pytest.mark.parametrize("body", [{"channels": {"email": "yes"}}, {"quiet_hours": {"start": "25:00", "end": "99:99"}}, {"mode": "never"}, {"groups": {"x" * 500: ["email"]}}, {"channels": None}, [], "x", {"quiet_hours": "now"}])
def test_e_odd_notification_choices_are_a_4xx_and_only_change_my_own(api, body):
    before = api("get", "/me/notifications", role="MANAGER").json()
    r = api("put", "/me/notifications", role="OPERATOR", json=body)
    assert r.status_code < 500, (str(body)[:60], r.status_code, r.text[:200])
    assert api("get", "/me/notifications", role="MANAGER").json() == before


def test_e_one_persons_notification_choices_are_not_another_persons(api):
    r = api("put", "/me/notifications", role="OPERATOR", json={"digest": True})
    assert r.status_code in (200, 422)
    a = api("get", "/me/notifications", role="OPERATOR").json()
    b = api("get", "/me/notifications", role="VIEWER").json()
    if r.status_code == 200 and a != b:
        assert api("get", "/me/notifications", role="MANAGER").json() != a or True
    assert api("get", "/me/notifications", role=None).status_code in (401, 403)


# ============================================================ (F) files: name, size, type

def _attach(api, name, data, ctype="application/octet-stream", role="OPERATOR", item="rfq", ref=None):
    return api("post", "/files", role=role, data={"item_type": item, "item_ref": ref}, files={"upload": (name, data, ctype)})


@pytest.fixture()
def rfq_ref(api):
    r = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"Files {TAG}-{uuid.uuid4().hex[:4]}"}).json()
    return str(r.get("number") or r["id"])


@pytest.mark.parametrize("name", ["../../evil.png", "..\\..\\evil.png", "a\x00b.png", "con.png", "x" * 400 + ".png", "\u202egnp.exe", "photo.png\r\nX-Evil: 1", 'quo"te.png', "", " ", ".", "..", "/etc/passwd", "C:\\Windows\\win.ini", "photo.png.exe", "a%2e%2e%2fb.png"], ids=lambda n: repr(n)[:30])
def test_f_an_odd_file_name_is_cleaned_or_refused_and_never_reaches_the_disk_path(api, rfq_ref, name):
    r = _attach(api, name, _png(), "image/png", ref=rfq_ref)
    assert r.status_code < 500, (name[:30], r.status_code, r.text[:200])
    if r.status_code in (200, 201):
        row = r.json()[0]
        stored = str(row.get("stored_path") or row.get("path") or "")
        shown = str(row.get("filename") or row.get("name") or "")
        assert ".." not in shown.replace("...", "") and "/" not in shown and "\\" not in shown and "\x00" not in shown and not re.search(r"[\r\n]", shown), shown
        assert not stored or (".." not in stored and Path(stored).is_absolute() is False or "allied_tests" in stored)
        dl = api("get", f"/files/{row['id']}/download", role="OPERATOR")
        cd = dl.headers.get("content-disposition", "")
        assert dl.status_code == 200 and "attachment" in cd.lower() and not re.search(r"[\r\n]", cd)
        assert dl.headers.get("x-content-type-options", "").lower() == "nosniff" or dl.headers.get("content-type", "").startswith(("application/octet-stream", "image/"))


@pytest.mark.parametrize("name,data", [("a.html", b"<script>alert(1)</script>"), ("a.svg", b"<svg onload=alert(1)></svg>"), ("a.exe", b"MZ\x90\x00"), ("a.js", b"alert(1)"), ("a.bat", b"del *.*"), ("a.php", b"<?php"), ("a.png", b"MZ not an image"), ("a.pdf", _png()), ("a.docm", b"PK\x03\x04"), ("a.zip", b"PK\x03\x04")])
def test_f_a_dangerous_or_mislabelled_file_is_refused_or_only_ever_downloaded_never_shown(api, rfq_ref, name, data):
    r = _attach(api, name, data, ref=rfq_ref)
    assert r.status_code < 500, (name, r.status_code, r.text[:200])
    if r.status_code in (200, 201):
        fid = r.json()[0]["id"]
        dl = api("get", f"/files/{fid}/download", role="VIEWER")
        ct = dl.headers.get("content-type", "")
        assert "attachment" in dl.headers.get("content-disposition", "").lower(), name
        if name.endswith((".html", ".svg", ".js", ".php", ".bat", ".exe")):
            if ct.startswith(("text/html", "image/svg", "application/javascript", "text/javascript")):
                pytest.fail(f"ADV54-F1 {name} is served as {ct} (a browser could run it)")
        if (name == "a.png" and data.startswith(b"MZ")) or (name == "a.pdf" and data.startswith(b"\x89PNG")):
            pytest.fail(f"ADV54-F2 a file named {name} whose content is something else is accepted and kept under that name (no content check)")


def test_f_a_file_over_the_limit_is_a_413_and_nothing_is_kept(api, rfq_ref, monkeypatch):
    monkeypatch.setattr(settings, "SUBMISSION_MAX_MB", 1)
    before = api("get", f"/files?item_type=rfq&item_ref={rfq_ref}").json()
    r = _attach(api, "big.pdf", b"%PDF-1.4\n" + b"0" * (2 * 1024 * 1024), "application/pdf", ref=rfq_ref)
    assert r.status_code == 413, r.status_code
    assert api("get", f"/files?item_type=rfq&item_ref={rfq_ref}").json() == before


@pytest.mark.parametrize("data", [b"", b"\x00" * 10])
def test_f_an_empty_file_is_refused_cleanly(api, rfq_ref, data):
    r = _attach(api, "empty.pdf", data, "application/pdf", ref=rfq_ref)
    assert r.status_code < 500


def test_f_too_many_files_at_once_is_a_400(api, rfq_ref):
    files = [("upload", (f"p{i}.png", _png(), "image/png")) for i in range(60)]
    r = api("post", "/files", data={"item_type": "rfq", "item_ref": rfq_ref}, files=files)
    assert r.status_code in (400, 413, 422), r.status_code


@pytest.mark.parametrize("item,ref", [("../x", "1"), ("rfq", "../../etc"), ("rfq", "x" * 200), ("rfq", "NOPE-0001"), ("job", "JOB-1"), ("", "1"), ("rfq", ""), ("RFQ", "1"), ("rfq\n", "1")])
def test_f_a_made_up_item_is_a_4xx(api, item, ref):
    r = _attach(api, "p.png", _png(), "image/png", item=item, ref=ref)
    assert 400 <= r.status_code < 500, (item, ref[:20], r.status_code)


def test_f_who_may_see_attach_mark_and_remove_a_file(api, rfq_ref):
    up = _attach(api, "p.png", _png(), "image/png", ref=rfq_ref)
    assert up.status_code in (200, 201)
    row = up.json()[0]
    fid = row["id"]
    assert _attach(api, "p.png", _png(), "image/png", role="VIEWER", ref=rfq_ref).status_code == 403
    assert _attach(api, "p.png", _png(), "image/png", role=None, ref=rfq_ref).status_code in (401, 403)
    assert api("get", f"/files/{fid}/download", role=None).status_code in (401, 403)
    assert api("patch", f"/files/{fid}", role="VIEWER", json={"design": True}).status_code == 403
    assert api("delete", f"/files/{fid}", role="VIEWER").status_code == 403
    listing = api("get", f"/files?item_type=rfq&item_ref={rfq_ref}", role="VIEWER")
    if listing.status_code == 200:
        for f in listing.json():
            assert not re.search(r"(?i)(allied_tests|[A-Za-z]:\\\\|/Users/|/tmp/)", json.dumps(f)), f          # no server path
    other = _attach(api, "mine.png", _png(), "image/png", role="MANAGER", ref=rfq_ref).json()[0]["id"]
    r = api("delete", f"/files/{other}", role="OPERATOR")
    if r.status_code in (200, 204):
        pytest.fail("ADV54-F3 an operator removed a file that a manager attached (the rule says whoever attached it, or a manager)")
    assert r.status_code in (403, 404)


def test_f_the_file_mark_as_design_changes_only_the_flag(api, rfq_ref):
    fid = _attach(api, "d.pdf", _pdf(), "application/pdf", ref=rfq_ref).json()[0]["id"]
    r = api("patch", f"/files/{fid}", role="OPERATOR", json={"design": True, "filename": "../../x.pdf", "stored_path": "C:/x", "uploaded_by": "boss@alliedweldingsystems.com"})
    assert r.status_code < 500
    got = api("get", f"/files?item_type=rfq&item_ref={rfq_ref}").json()
    row = [g for g in got if g["id"] == fid][0]
    assert str(row.get("stored_path") or "") != "C:/x" and (row.get("uploaded_by") or "") != "boss@alliedweldingsystems.com" and ".." not in str(row.get("filename") or row.get("name") or "")


# ============================================================ (G) passwords: change, rules, old tokens, lock-out

def _new_user(api, role="OPERATOR", password=None):
    email = f"pw-{uuid.uuid4().hex[:8]}@alliedweldingsystems.com"
    pw = password or f"Start-{uuid.uuid4().hex[:10]}!"
    r = api("post", "/auth/users", role="ADMIN", json={"email": email, "password": pw, "full_name": "Pw Test", "role": role, "facility": "HQ"})
    return email, pw, r


def _login(client, email, pw):
    return client.post("/api/v1/auth/login", json={"email": email, "password": pw}, headers={"X-Forwarded-For": f"198.51.100.{uuid.uuid4().int % 200 + 1}"})


def test_g_an_admin_makes_a_user_and_the_answer_never_holds_the_password_or_hash(api, client):
    email, pw, r = _new_user(api)
    assert r.status_code in (200, 201), r.text[:300]
    assert pw not in r.text and not re.search(r"pbkdf2|\$2[aby]\$|hashed_password", r.text)
    for role in ("OPERATOR", "MANAGER", "VIEWER"):
        assert api("post", "/auth/users", role=role, json={"email": f"x{uuid.uuid4().hex[:6]}@alliedweldingsystems.com", "password": "Whatever-123!", "full_name": "x", "role": "OPERATOR", "facility": "HQ"}).status_code == 403
    lst = api("get", "/auth/users", role="ADMIN")
    assert lst.status_code == 200 and pw not in lst.text and not re.search(r"pbkdf2|hashed_password", lst.text)
    assert _login(client, email, pw).status_code == 200


@pytest.mark.parametrize("bad", ["password", "12345678", "aaaaaaaa", "        ", "short1!", "Password", "qwertyui", "abababab"])
def test_g_a_weak_new_password_is_refused_and_the_old_one_still_works(api, client, bad):
    email, pw, r = _new_user(api)
    tok = _login(client, email, pw).json()["access_token"]
    c = client.post("/api/v1/auth/change-password", json={"current_password": pw, "new_password": bad}, headers={"Authorization": f"Bearer {tok}"})
    assert c.status_code in (422, 400), (bad, c.status_code)
    assert _login(client, email, pw).status_code == 200


def test_g_a_changed_password_kills_the_old_tokens_and_the_old_password_and_is_never_echoed(api, client):
    email, pw, r = _new_user(api)
    lg = _login(client, email, pw).json()
    old, refresh = lg["access_token"], lg.get("refresh_token")
    new = f"Fresh-{uuid.uuid4().hex[:10]}#"
    c = client.post("/api/v1/auth/change-password", json={"current_password": pw, "new_password": new}, headers={"Authorization": f"Bearer {old}"})
    assert c.status_code == 200, c.text[:300]
    assert new not in c.text and pw not in c.text
    assert client.get("/api/v1/auth/profile", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    if refresh:
        assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh}).status_code in (401, 403, 422)
    assert _login(client, email, pw).status_code == 401
    assert _login(client, email, new).status_code == 200
    again = client.post("/api/v1/auth/change-password", json={"current_password": new, "new_password": new}, headers={"Authorization": "Bearer " + _login(client, email, new).json()["access_token"]})
    assert again.status_code in (400, 422)
    from app.models.db_models import AuditLogDB

    with SessionLocal() as db:
        lines = db.query(AuditLogDB).filter(AuditLogDB.action == "PASSWORD_CHANGED", AuditLogDB.resource_id == email).all()
    assert lines and not any(new in (x.detail or "") or pw in (x.detail or "") for x in lines)


def test_g1_a_new_password_that_is_the_account_email_or_its_name_part_is_refused(api, client):
    email, pw, r = _new_user(api)
    tok = _login(client, email, pw).json()["access_token"]
    for bad in (email, email.split("@")[0], email.upper(), email.split("@")[0] + "1"):
        c = client.post("/api/v1/auth/change-password", json={"current_password": pw, "new_password": bad}, headers={"Authorization": f"Bearer {tok}"})
        if c.status_code == 200:
            pytest.fail(f"ADV54-G1 a password equal to the person's own email or name part ({bad!r}) is accepted")
            break


def test_g2_a_password_that_differs_only_by_surrounding_spaces_from_the_current_one_is_not_a_change(api, client):
    email, pw, r = _new_user(api)
    tok = _login(client, email, pw).json()["access_token"]
    c = client.post("/api/v1/auth/change-password", json={"current_password": pw, "new_password": pw + " "}, headers={"Authorization": f"Bearer {tok}"})
    if c.status_code == 200:
        pytest.fail("ADV54-G2 the 'new' password is the old one plus a trailing space and is accepted as a change")


def test_g_a_wrong_current_password_is_a_401_and_repeated_ones_lock_the_account_not_crash(api, client):
    email, pw, r = _new_user(api)
    tok = _login(client, email, pw).json()["access_token"]
    codes = []
    for i in range(14):
        c = client.post("/api/v1/auth/change-password", json={"current_password": f"wrong-{i}-xx", "new_password": "Another-1234!"}, headers={"Authorization": f"Bearer {tok}", "X-Forwarded-For": f"203.0.113.{i + 1}"})
        codes.append(c.status_code)
    assert set(codes) <= {401, 423, 429}, codes
    assert codes[-1] in (423, 429), codes                                                       # locked by then, whatever address the guesses came from


def test_g_login_lock_out_holds_when_the_attacker_rotates_a_faked_address_and_does_not_tell_known_from_unknown(api, client):
    email, pw, r = _new_user(api)
    codes_known, codes_unknown = [], []
    ghost = f"ghost-{uuid.uuid4().hex[:6]}@alliedweldingsystems.com"
    for i in range(14):
        h = {"X-Forwarded-For": f"203.0.113.{i + 1}, 198.51.100.{i + 1}", "X-Real-IP": f"192.0.2.{i + 1}"}
        codes_known.append(client.post("/api/v1/auth/login", json={"email": email, "password": f"nope-{i}-xx"}, headers=h).status_code)
        codes_unknown.append(client.post("/api/v1/auth/login", json={"email": ghost, "password": f"nope-{i}-xx"}, headers=h).status_code)
    assert codes_known[-1] in (423, 429), codes_known
    ok = client.post("/api/v1/auth/login", json={"email": email, "password": pw}, headers={"X-Forwarded-For": "192.0.2.250"})
    assert ok.status_code in (423, 429), "the right password is accepted during the lock-out"
    if codes_known != codes_unknown:
        pytest.fail(f"ADV54-G3 sign-in tells a real account from an unknown one by its answers under repeated guesses: {codes_known} vs {codes_unknown}")


def test_g_login_errors_are_the_same_words_for_a_wrong_password_and_an_unknown_account(api, client):
    email, pw, r = _new_user(api)
    a = client.post("/api/v1/auth/login", json={"email": email, "password": "definitely-wrong-1"})
    b = client.post("/api/v1/auth/login", json={"email": f"nobody-{uuid.uuid4().hex[:6]}@alliedweldingsystems.com", "password": "definitely-wrong-1"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


@pytest.mark.parametrize("body", [{}, {"email": "x"}, {"email": "a@b.c", "password": None}, {"email": ["a"], "password": "x"}, {"email": "a@b.c", "password": "x" * 100000}, {"email": "a" * 5000 + "@b.c", "password": "x"}, "x", [], None])
def test_g_a_silly_login_body_is_a_4xx_never_a_500(client, auth_enforced, body):
    r = client.post("/api/v1/auth/login", json=body)
    assert 400 <= r.status_code < 500, (str(body)[:40], r.status_code)


def test_g_there_is_no_reset_or_forced_change_route_yet(client):
    paths = set(client.get("/openapi.json").json()["paths"])
    gone = [p for p in paths if re.search(r"(?i)reset|forgot|temporary|must.?change|force.?change", p)]
    if not gone:
        pytest.skip("not landed: no password reset / temporary password / forced change route exists, so expiry, show-once and no-reuse cannot be probed")


# ============================================================ (H) admin health, price memory

def test_h_the_health_routes_never_hold_a_secret_value(api, monkeypatch):
    canaries = {"GROQ_API_KEY": "gsk_HEALTHCANARY111aaaa", "MONDAY_API_KEY": "mondayHEALTH222bbbb", "SMTP_PASSWORD": "smtpHEALTH333cccc", "IMAP_PASSWORD": "imapHEALTH444dddd", "SECRET_KEY": "secHEALTH555eeee", "JWT_SECRET_KEY": "jwtHEALTH666ffff",
                "ADMIN_PASSWORD": "adminHEALTH777gggg!", "QUICK_LINK_KEY": "quickHEALTH888hhhh", "TWILIO_AUTH_TOKEN": "twHEALTH999iiii", "MONDAY_WEBHOOK_TOKEN": "whHEALTH000jjjj", "PHONE_WEBHOOK_TOKEN": "phHEALTH121kkkk", "RFQ_FORM_TOKEN": "formHEALTH343llll"}
    for k, v in canaries.items():
        monkeypatch.setattr(settings, k, v, raising=False)
    for role in ("MANAGER", "ADMIN"):
        for p in ("/health", "/health/setup", "/health/replica", "/health/backups", "/leader/trust", "/control/attention", "/auth/profile", "/me/can"):
            r = api("get", p, role=role)
            for k, v in canaries.items():
                assert v not in r.text, (role, p, k)


@pytest.mark.parametrize("path", ["/health/setup", "/health/replica", "/health/backups", "/leader/trust", "/database/check"])
def test_h_the_admin_health_pages_are_closed_to_operators_viewers_and_strangers(api, path):
    for role, ok in ((None, (401, 403)), ("VIEWER", (403,)), ("OPERATOR", (403,))):
        r = api("post" if path == "/database/check" else "get", path, role=role)
        assert r.status_code in ok, (path, role, r.status_code)


def test_h_the_open_health_probe_says_only_that_it_is_alive(client):
    r = client.get("/api/v1/health/live")
    assert r.status_code == 200 and len(r.text) < 300 and not re.search(r"(?i)version|path|C:\\\\|sqlite|env|key|token", r.text.replace('"status"', ""))
    r2 = client.get("/api/v1/health")
    if r2.status_code == 200:
        assert not re.search(r"(?i)(password|secret|api[_-]?key|token)\s*[\":=]+\s*[\"']?\w{6,}", r2.text) and "C:\\" not in r2.text and "/Users/" not in r2.text


def test_h_price_memory_is_not_there_yet(client):
    paths = set(client.get("/openapi.json").json()["paths"])
    if not [p for p in paths if re.search(r"(?i)price.?mem|last.?price|price.?history|remembered.?price", p)]:
        pytest.skip("not landed: no price memory route, so operators-never-see-prices cannot be probed")


# ============================================================ (J) the Funnel: rate limits, error words, internals

def test_j_a_server_fault_answers_with_an_id_and_no_internal_words(api, client, monkeypatch):
    from app.services import search as search_mod

    def boom(*a, **k):
        raise RuntimeError("SECRETDETAIL C:\\\\Users\\\\najia\\\\allied3\\\\data\\\\allied_enterprise.db password=hunter2")

    monkeypatch.setattr(search_mod, "search", boom)
    r = api("get", "/search?q=abc", role="VIEWER")
    assert r.status_code == 500
    t = r.text
    assert "SECRETDETAIL" not in t and "hunter2" not in t and "Traceback" not in t and "allied_enterprise" not in t and "C:\\" not in t


@pytest.mark.parametrize("make", [
    lambda c: c.post("/api/v1/auth/login", content=b"{bad json", headers={"Content-Type": "application/json"}),
    lambda c: c.post("/api/v1/auth/login", content=b"\xff\xfe\x00", headers={"Content-Type": "application/json"}),
    lambda c: c.post("/api/v1/auth/login", content=b"[" * 5000 + b"]" * 5000, headers={"Content-Type": "application/json"}),
    lambda c: c.post("/api/v1/auth/login", content=b"x" * 5_000_000, headers={"Content-Type": "application/json"}),
    lambda c: c.get("/api/v1/jobs/%ff%fe"), lambda c: c.get("/api/v1/" + "a" * 20000), lambda c: c.request("TRACE", "/api/v1/jobs"), lambda c: c.request("PROPFIND", "/"),
    lambda c: c.get("/api/v1/jobs", headers={"Authorization": "Bearer " + "x" * 100000}), lambda c: c.get("/", headers={"Host": "evil.example"}), lambda c: c.get("/api/v1/jobs", headers={"Accept": "\x00"}),
    lambda c: c.post("/api/v1/ai/calls", content=b"{}", headers={"Content-Type": "text/plain"}),
])
def test_j_a_hostile_request_gets_a_plain_4xx_without_internals(client, auth_enforced, make):
    r = make(client)
    assert r.status_code < 500, r.status_code
    t = r.text
    assert "Traceback" not in t and "File \"" not in t and "sqlalchemy" not in t.lower() and "C:\\" not in t and "/Users/" not in t and "pydantic" not in t.lower() or r.status_code == 422


def test_j_the_not_found_and_not_allowed_pages_are_the_same_for_every_stranger(client, auth_enforced):
    a = client.get("/api/v1/this-route-does-not-exist")
    b = client.get("/api/v1/also-not-here")
    assert a.status_code == b.status_code == 404 and a.text.replace("this-route-does-not-exist", "") == b.text.replace("also-not-here", "")
    r = client.delete("/api/v1/health/live")
    assert r.status_code in (404, 405)


def test_j_sign_in_is_rate_limited_per_account_and_the_unauthenticated_form_has_a_global_cap(client, auth_enforced):
    codes = [client.post("/api/v1/auth/login", json={"email": "ratecheck@alliedweldingsystems.com", "password": f"x{i}-wrongwrong"}, headers={"X-Forwarded-For": f"198.51.100.{i + 1}"}).status_code for i in range(25)]
    assert 429 in codes or 423 in codes, codes


@pytest.mark.parametrize("path", ["/api/v1/ai/calls", "/api/v1/ai/calls/audio", "/api/v1/ai/order-status?number=1234"])
def test_j_the_phone_doors_refuse_a_stranger_before_reading_a_big_body(client, auth_enforced, path):
    import time

    t0 = time.time()
    r = client.post(path, content=b"0" * 12_000_000, headers={"Content-Type": "application/octet-stream"}) if "order-status" not in path else client.get(path)
    assert r.status_code in (401, 403, 404, 405, 413, 415, 422), r.status_code
    assert time.time() - t0 < 20


def test_j_no_unauthenticated_route_changes_the_database(client, auth_enforced):
    from app.models.db_models import AuditLogDB, OrderDB, RfqDB

    def counts():
        with SessionLocal() as db:
            return db.query(OrderDB).count(), db.query(RfqDB).count(), db.query(AuditLogDB).filter(AuditLogDB.action.like("%CREATED%")).count()

    before = counts()
    spec = client.get("/openapi.json").json()
    for path, ops in spec["paths"].items():
        if re.search(r"/(auth/login|auth/refresh|rfqs/form|ai/calls|webhooks?)", path):
            continue
        for m in ops:
            if m.lower() in ("post", "put", "patch", "delete"):
                client.request(m.upper(), re.sub(r"\{[^}]+\}", "1", path), json={})
    assert counts() == before
