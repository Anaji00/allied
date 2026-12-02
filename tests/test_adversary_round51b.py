"""Round 51b (adversary): the whole system, not only the copilot. (1) money visibility across every GET route and download for operators and viewers; (2) auth and role on every route: no token,
expired, forged, wrong key, each of the four roles; (3) outbound guard / redaction firewall on the newest paths; (4) pricing and Sage export (formula cells, rounding, markups, tariff, floor);
(5) payments and tranches; (6) migrations on scratch databases only; (7) time: Chicago vs UTC at midnight, DST, month and year ends; (8) concurrency; (9) backup and restore on a scratch copy;
(10) the frontend source (grep only). Temp DB and fakes only; nothing real is touched or sent. xfail(strict=False, reason="ADV51b-xx ...") marks holes."""
import io
import json
import os
import re
import smtplib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import OrderDB, SageInvoiceDB
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
REPO = Path(__file__).resolve().parents[1]
BOSS = {"email": f"boss51b-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}


def _ID(v):
    return format(abs(hash(repr(v))) % 10**7, "x")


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
    heads = {r: {"Authorization": "Bearer " + staff_token(f"b51-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"b51-{role.lower()}-{TAG}@alliedweldingsystems.com"
    call.heads = heads
    return call


# ============================================================ seed: distinctive money everywhere a screen could show it

SECRETS = {"expense": "6543210.98", "unit": "4321.09", "po_total": "8642.18", "owed": "5555555.55", "tail_b": "6543210", "tail_c": "8642.18", "tail_d": "4321.09"}      # order REVENUE is visible to every role by the owner's rule (cost and margin are not)


def _norm(s: str) -> str:
    return re.sub(r"(?<=\d)[,  ](?=\d{3}\b)", "", s)


def _has_secret(text: str):
    t = _norm(text)
    return [k for k, v in SECRETS.items() if v in t]


@pytest.fixture(scope="module")
def world():
    """One order, one job with an approved PO, one RFQ, one Sage invoice: all carrying the distinctive amounts. Returns the ids a path may ask for."""
    from tests.test_adversary_round43 import _po

    so = f"6{uuid.uuid4().int % 10**5:05d}"
    with SessionLocal() as db:
        o = OrderDB(order_id=f"W{uuid.uuid4().hex[:6]}", customer_po_number=f"SWEEP-{TAG}", sales_order_number=so, customer_id="C-SW", customer_name=f"Sweep Co {TAG}", total_revenue=7654321.99, total_expense=6543210.98,
                    status="OPEN", line_items=[{"item_id": f"SW-{TAG}", "description": "sweep plate", "quantity": 2, "unit_price": 3827160.995}])
        db.add(o)
        db.add(SageInvoiceDB(invoice_number=f"INV-SW-{TAG}", customer_id="C-SW", customer_name=f"Sweep Co {TAG}", invoice_date="2026-01-01", due_date="2026-02-01", total=5555555.55, amount_due=5555555.55))
        db.commit()
        order_pk, order_id = o.id, o.order_id
    po, j, v = _po(approve=True, monday=False)
    from app.services.coordination import rfqs

    r = rfqs.create({"customer": f"Sweep Co {TAG}", "contact_email": f"sw-{TAG}@sweep-example.test", "subject": f"sweep {TAG}", "items": [{"description": "liner", "quantity": 2}]}, BOSS, announce=False)
    return {"so": so, "order_id": order_id, "order_pk": order_pk, "po_id": po["id"], "po_number": po.get("po_number"), "job_ref": j["ref"], "job_id": j["id"], "rfq": r["number"], "rfq_id": r["id"],
            "customer": f"Sweep Co {TAG}", "vendor": v["vendor_name"], "invoice": f"INV-SW-{TAG}"}


def _openapi(client):
    return client.get("/openapi.json").json() if client.get("/openapi.json").status_code == 200 else __import__("app.main", fromlist=["app"]).app.openapi()


_PARAM_GUESS = {"order_id": "order_id", "so": "so", "sales_order": "so", "sales_order_number": "so", "so_number": "so", "po_id": "po_id", "po": "po_id", "po_number": "po_number", "job": "job_ref", "ref": "job_ref",
                "job_id": "job_id", "job_ref": "job_ref", "rfq": "rfq", "rfq_id": "rfq", "number": "rfq", "customer": "customer", "vendor": "vendor", "invoice": "invoice", "invoice_number": "invoice", "id": "po_id",
                "account": "customer", "account_id": "customer", "email": "email", "company": "customer", "name": "customer", "item_id": "order_id", "mail_id": "po_id", "lead_id": "po_id", "shipment_id": "po_id"}
_SKIP = re.compile(r"/(login|refresh|logout|health/backups/run|backups/run|run|send|push|export-all|import|restore|reset|shutdown|webhook|public)(/|$)|/stream$|/events$|/webhooks?/|/docs|/redoc|/openapi", re.I)


def _concrete(path: str, world) -> str:
    def sub(m):
        name = m.group(1)
        key = _PARAM_GUESS.get(name, None)
        return str(world.get(key, "1")) if key else "1"

    return re.sub(r"\{([^}:]+)(?::[^}]+)?\}", sub, path)


def _get_paths(client):
    spec = _openapi(client)
    out = []
    for p, ms in spec["paths"].items():
        if "get" in ms and not _SKIP.search(p):
            out.append(p)
    return sorted(out)


def _scan_body(resp) -> str:
    ct = resp.headers.get("content-type", "")
    data = resp.content
    if "zip" in ct or "spreadsheet" in ct or data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith((".xml", ".csv", ".txt", ".json")))
        except Exception:  # noqa: BLE001
            return data.decode("latin-1", "ignore")
    if data[:4] == b"%PDF":
        import re as _re
        import zlib

        texts = []
        for m in _re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, _re.S):
            try:
                texts.append(zlib.decompress(m.group(1)).decode("latin-1", "ignore"))
            except Exception:  # noqa: BLE001
                texts.append(m.group(1).decode("latin-1", "ignore"))
        return data.decode("latin-1", "ignore") + " ".join(texts)
    return data.decode("utf-8", "ignore")


# ============================================================ (1) money visibility: every GET route, operator and viewer

def test_no_get_route_shows_an_operator_or_a_viewer_any_of_the_seeded_amounts(api, client, world):
    leaks, count = [], 0
    for path in _get_paths(client):
        if "import-paperwork" in path:
            continue                                                    # its own test below (ADV51b-P1)
        url = _concrete(path, world)
        for role in ("OPERATOR", "VIEWER"):
            try:
                r = api("get", url, role=role)
            except Exception as exc:  # noqa: BLE001
                leaks.append((role, path, f"EXC {type(exc).__name__}"))
                continue
            count += 1
            hit = _has_secret(_scan_body(r))
            if hit:
                leaks.append((role, path, r.status_code, hit))
    assert count > 300
    assert not leaks, leaks[:15]


def test_the_same_routes_do_show_a_manager_the_money_so_the_sweep_is_not_blind(api, client, world):
    seen = False
    for path in _get_paths(client):
        r = api("get", _concrete(path, world), role="MANAGER")
        if _has_secret(_scan_body(r)):
            seen = True
            break
    assert seen, "no route showed the seeded money to a manager: the seed or the path mapping is wrong"


def test_no_get_route_answers_a_500_for_any_role_with_realistic_ids(api, client, world):
    bad = []
    for path in _get_paths(client):
        url = _concrete(path, world)
        for role in ROLES:
            r = api("get", url, role=role)
            if r.status_code in (500, 501, 502, 504):
                bad.append((role, path, r.status_code))
    assert not bad, bad[:20]


def test_error_messages_and_the_openapi_examples_carry_no_seeded_money(api, client, world):
    spec = json.dumps(_openapi(client))
    assert not _has_secret(spec)
    for path in ("/orders/nope-" + TAG, f"/orders/{world['so']}/nope", "/po/xyz", "/jobs/%00", "/accounts/customer:" + world["customer"]):
        for role in ("OPERATOR", "VIEWER"):
            assert not _has_secret(api("get", path, role=role).text), (role, path)
    for role in ("OPERATOR", "VIEWER"):
        for q in ("expense", "unit cost", "margin", world["customer"], world["so"], world["vendor"]):
            out = api("get", "/search", role=role, params={"q": q})
            assert not _has_secret(out.text), (role, q)


@pytest.mark.xfail(strict=False, reason="ADV51b-P1 GET /purchase-orders/{id}/import-paperwork (the customs invoice and packing list facts) answers an OPERATOR with the PO's unit cost and total (the owner's rule of 26 Nov: an operator may draft and edit a PO but prices and totals come back null). The route is require_operator and builds the facts straight from the PO lines with no hide_po. The commercial invoice PDF beside it prints those prices too (customs needs them), so the question for the owner is whether operators may produce it. Fix: blank unit cost and totals in the JSON (and refuse the invoice PDF) for roles that cannot see PO money")
def test_p1_the_import_paperwork_facts_show_an_operator_no_po_price(api, world):
    out = api("get", f"/purchase-orders/{world['po_id']}/import-paperwork", role="OPERATOR")
    assert out.status_code in (401, 403, 404, 422) or not _has_secret(_scan_body(out)), out.text[:300]
    for kind in ("commercial-invoice.pdf", "packing-list.pdf"):
        pdf = api("get", f"/purchase-orders/{world['po_id']}/{kind}", role="OPERATOR")
        assert not _has_secret(_scan_body(pdf)), kind


# ============================================================ (2) auth and role on every route

_PUBLIC = re.compile(r"^/api/v1/(health(/live)?|auth/login|auth/refresh|public/.*|intake/.*|rfq-form/.*|assistant/quick/.*|webhooks?/.*|monday/webhook.*)$|^/$|^/api/v1/rfqs/form$|^/(docs|redoc|openapi\.json)$|^/api/v1/health/.*$", re.I)


def _all_ops(client):
    spec = _openapi(client)
    return sorted((m.upper(), p) for p, ms in spec["paths"].items() for m in ms if m in ("get", "post", "put", "patch", "delete"))


def test_every_route_without_a_token_is_refused_except_the_public_ones(client, world, auth_enforced):
    open_routes = []
    for method, path in _all_ops(client):
        if _SKIP.search(path) and "health" not in path:
            continue
        r = client.request(method, _concrete(path, world), json={} if method != "GET" else None)
        if r.status_code not in (401, 403, 405, 422) and not _PUBLIC.match(path):
            open_routes.append((method, path, r.status_code))
    assert not open_routes, open_routes[:25]


@pytest.mark.parametrize("how", ["expired", "wrong_key", "alg_none", "tampered", "refresh_as_access", "other_subject_unknown", "empty", "garbage", "bearer_only", "huge"], ids=_ID)
def test_a_bad_token_of_every_kind_is_refused_on_sample_routes(client, auth_enforced, how):
    import base64

    from app.core.security import create_access_token, create_refresh_token
    import jwt as _jwt

    email = f"b51-operator-{TAG}@alliedweldingsystems.com"
    staff_token(email, "OPERATOR")
    good = create_access_token({"sub": email, "email": email})
    parts = good.split(".")
    tokens = {
        "expired": create_access_token({"sub": email, "email": email}, expires_delta=timedelta(minutes=-5)),
        "wrong_key": _jwt.encode({"sub": email, "email": email, "type": "access", "exp": datetime.now(timezone.utc) + timedelta(hours=1)}, "not-the-key", algorithm=settings.JWT_ALGORITHM),
        "alg_none": base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode() + "." + parts[1] + ".",
        "tampered": parts[0] + "." + base64.urlsafe_b64encode(json.dumps({"sub": "boss@alliedweldingsystems.com", "email": "boss@alliedweldingsystems.com", "role": "ADMIN", "type": "access", "exp": 9999999999}).encode()).rstrip(b"=").decode() + "." + parts[2],
        "refresh_as_access": create_refresh_token({"sub": email, "email": email}),
        "other_subject_unknown": create_access_token({"sub": f"nobody-{TAG}@alliedweldingsystems.com", "email": f"nobody-{TAG}@alliedweldingsystems.com"}),
        "empty": "", "garbage": "not.a.jwt", "bearer_only": "Bearer", "huge": "a" * 20000,
    }
    h = {"Authorization": "Bearer " + tokens[how]}
    for method, path, body in (("GET", "/api/v1/orders", None), ("GET", "/api/v1/accounts", None), ("GET", "/api/v1/auth/users", None), ("POST", "/api/v1/auth/users/import", {"text": "x"}),
                               ("POST", "/api/v1/assistant/chat", {"messages": [{"role": "user", "content": "hi"}]}), ("GET", "/api/v1/boards", None), ("GET", "/api/v1/purchase-orders", None)):
        r = client.request(method, path, headers=h, json=body)
        assert r.status_code in (401, 403), (how, method, path, r.status_code)


def test_the_four_roles_only_ever_gain_access_going_up_on_every_get_route(api, client, world):
    rank = {"VIEWER": 0, "OPERATOR": 1, "MANAGER": 2, "ADMIN": 3}
    bad = []
    for path in _get_paths(client):
        url = _concrete(path, world)
        allowed = {r: api("get", url, role=r).status_code not in (401, 403) for r in ROLES}
        for lo in ROLES:
            for hi in ROLES:
                if rank[lo] < rank[hi] and allowed[lo] and not allowed[hi]:
                    bad.append((path, lo, hi))
    assert not bad, bad[:15]


_VIEWER_MAY = re.compile(r"/(auth/(change-password|logout|refresh|login)|assistant/(chat|chat/stream|voice-command|actions.*|lookup/.*)|alerts/(test|read.*|ack.*|snooze.*|[0-9]+/.*|inbox.*|preferences.*|me.*)|notifications.*|me(/.*)?|preferences.*|profile.*|mail/.*/(handled|read)|search.*|feedback.*|workspace/views/.*/pin|conversations/read-all|leads/roi-calculator)$", re.I)


def test_a_viewer_cannot_write_anything_except_their_own_account_chat_and_alert_state(api, client, world):
    wrote = []
    for method, path in _all_ops(client):
        if method == "GET" or _SKIP.search(path) and not re.search(r"/(login|refresh|logout)", path):
            continue
        if _VIEWER_MAY.search(path):
            continue
        for body in ({}, {"text": "x", "name": "x", "email": f"v-{TAG}@x.test", "confirm": False}):
            r = api(method.lower(), _concrete(path, world), role="VIEWER", json=body)
            if 200 <= r.status_code < 300:
                wrote.append((method, path, r.status_code))
                break
    assert not wrote, wrote[:25]


def test_an_operator_cannot_reach_the_manager_and_admin_only_routes_by_any_method(api, client, world):
    leaks = []
    for method, path in _all_ops(client):
        if _SKIP.search(path) and not re.search(r"/(login|refresh|logout)", path):
            continue
        url = _concrete(path, world)
        m = api(method.lower(), url, role="MANAGER", json={} if method != "GET" else None)
        o = api(method.lower(), url, role="OPERATOR", json={} if method != "GET" else None)
        if m.status_code in (401, 403) and o.status_code not in (401, 403):
            leaks.append((method, path, o.status_code))
        a = api(method.lower(), url, role="ADMIN", json={} if method != "GET" else None)
        if a.status_code in (401, 403) and m.status_code not in (401, 403):
            leaks.append((method, path, "manager reaches admin-only", m.status_code))
    assert not leaks, leaks[:20]


def test_the_call_webhook_and_the_order_lookup_for_callers_refuse_a_request_without_a_token_or_secret(client, auth_enforced):
    assert client.get("/api/v1/ai/order-status", params={"number": "12345"}).status_code in (401, 403)
    assert client.post("/api/v1/ai/calls", json={"transcript": "hello this is a call", "from_number": "+15550100", "call_id": "x"}).status_code in (401, 403)
    assert client.get("/api/v1/ai/order-status", params={"number": "12345"}, headers={"Authorization": "Bearer nope"}).status_code in (401, 403)
    assert client.post("/api/v1/ai/calls", json={"transcript": "hello this is a call", "from_number": "+15550100", "call_id": "x"}, headers={"X-Webhook-Secret": "wrong"}).status_code in (401, 403)


# ============================================================ (6) migrations, only on scratch databases

def _chain():
    revs = {}
    for f in (REPO / "migrations" / "versions").glob("*.py"):
        t = f.read_text(encoding="utf-8")
        r = re.search(r"^revision(?:: str)? = ['\"]([^'\"]+)", t, re.M)
        d = re.search(r"^down_revision[^=]*= ['\"]?([^'\"\n ]+)", t, re.M)
        if r:
            revs[r.group(1)] = (d.group(1) if d and d.group(1) != "None" else None)
    order, seen = [], set()
    child = {v: k for k, v in revs.items() if v}
    cur = next(k for k, v in revs.items() if v is None)
    while cur and cur not in seen:
        order.append(cur)
        seen.add(cur)
        cur = child.get(cur)
    return order


def _alembic(db: Path, *args, check=True):
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(db).replace("\\", "/"))
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=REPO, env=env, capture_output=True, text=True, timeout=400)
    if check:
        assert r.returncode == 0, (args, (r.stderr or r.stdout)[-500:])
    return r


def _scratch(prefix):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    p = d / "scratch.db"
    assert "allied_enterprise" not in str(p)
    return p


def test_the_migration_chain_is_one_straight_line_to_a_single_head():
    order = _chain()
    assert len(order) == len(set(order)) >= 30
    r = _alembic(_scratch("mig51_heads_"), "heads")
    assert r.stdout.count("(head)") == 1 and order[-1] in r.stdout


@pytest.mark.parametrize("pick", [0, 7, 15, 25, -2], ids=_ID)
def test_an_old_database_upgrades_to_head_keeps_its_rows_and_the_newest_step_undoes_cleanly(pick):
    order = _chain()
    rev = order[pick]
    db = _scratch("mig51_old_")
    _alembic(db, "upgrade", rev)
    c = sqlite3.connect(db)
    tables = [r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' and name != 'alembic_version'")]
    before = {t: c.execute(f'select count(*) from "{t}"').fetchone()[0] for t in tables}
    if "users" in tables:
        cols = [r[1] for r in c.execute("pragma table_info(users)")]
        if {"user_id", "email", "hashed_password", "full_name", "role", "facility"} <= set(cols):
            c.execute("insert into users (user_id, email, hashed_password, full_name, role, facility) values (?, ?, 'x', 'Old User', 'VIEWER', 'HQ')", (uuid.uuid4().hex, f"old-{TAG}@x.test"))
            c.commit()
            before["users"] += 1
    c.close()
    _alembic(db, "upgrade", "head")
    c = sqlite3.connect(db)
    after = {t: c.execute(f'select count(*) from "{t}"').fetchone()[0] for t in before}
    assert after == before and c.execute("pragma integrity_check").fetchone()[0] == "ok"
    assert c.execute("select version_num from alembic_version").fetchone()[0] == order[-1]
    c.close()
    _alembic(db, "downgrade", "-1")
    _alembic(db, "upgrade", "head")
    c = sqlite3.connect(db)
    assert c.execute("pragma integrity_check").fetchone()[0] == "ok" and c.execute("select version_num from alembic_version").fetchone()[0] == order[-1]
    c.close()


def test_a_database_newer_than_the_app_is_left_alone_and_the_app_says_so():
    db = _scratch("mig51_newer_")
    _alembic(db, "upgrade", "head")
    c = sqlite3.connect(db)
    c.execute("update alembic_version set version_num='zz9999future00'")
    c.commit()
    before = c.execute("select name from sqlite_master order by name").fetchall()
    c.close()
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(db).replace("\\", "/"))
    code = "import os, json; from app.core import database as d; d.init_database(); print('STATE', json.dumps({k: str(v)[:80] for k, v in d.schema_state.items()}))"
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-400:]
    state = json.loads(re.search(r"STATE (\{.*\})", r.stdout).group(1))
    assert state["mode"] == "newer" and "zz9999future00" in state["database_revision"]
    c = sqlite3.connect(db)
    assert c.execute("select version_num from alembic_version").fetchone()[0] == "zz9999future00" and c.execute("select name from sqlite_master order by name").fetchall() == before
    c.close()


def test_a_database_with_tables_but_no_version_is_stamped_at_the_baseline_not_head():
    order = _chain()
    db = _scratch("mig51_nover_")
    _alembic(db, "upgrade", order[0])
    c = sqlite3.connect(db)
    c.execute("drop table alembic_version")
    c.commit()
    c.close()
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(db).replace("\\", "/"))
    code = "import os; from app.core import database as d; d.init_database(); print('OK')"
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True, text=True, timeout=400)
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr[-400:]
    c = sqlite3.connect(db)
    assert c.execute("select version_num from alembic_version").fetchone()[0] == order[-1] and c.execute("pragma integrity_check").fetchone()[0] == "ok"
    c.close()


# ============================================================ (9) backup and restore, on scratch copies

def _backup_cli(*args):
    return subprocess.run([sys.executable, "scripts/backup.py", *args], cwd=REPO, capture_output=True, text=True, timeout=300)


def _seed_scratch_db():
    db = _scratch("bak51_")
    _alembic(db, "upgrade", "head")
    c = sqlite3.connect(db)
    c.execute("insert into users (user_id, email, hashed_password, full_name, role, facility) values (?, ?, 'h', 'Backup User', 'VIEWER', 'HQ')", (uuid.uuid4().hex, f"bak-{TAG}@x.test"))
    c.commit()
    c.close()
    return db


def test_the_backup_script_copies_verifies_and_the_copy_restores_exactly():
    db = _seed_scratch_db()
    dest = db.parent / "backups"
    r = _backup_cli("--db", str(db), "--dest", str(dest))
    assert r.returncode == 0 and "Backup complete and verified" in r.stdout, r.stdout[-300:]
    copies = list(dest.glob("allied_enterprise_*.db"))
    assert len(copies) == 1
    v = _backup_cli("--verify-only", str(copies[0]))
    assert v.returncode == 0 and "users=1" in v.stdout
    restored = db.parent / "restored.db"
    restored.write_bytes(copies[0].read_bytes())
    a, b = sqlite3.connect(db), sqlite3.connect(restored)
    for t in [x[0] for x in a.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]:
        assert a.execute(f'select count(*) from "{t}"').fetchone()[0] == b.execute(f'select count(*) from "{t}"').fetchone()[0], t
    assert b.execute("pragma integrity_check").fetchone()[0] == "ok"
    a.close()
    b.close()


@pytest.mark.parametrize("what", ["missing_db", "not_a_database", "truncated"], ids=_ID)
def test_the_backup_script_fails_loudly_on_a_bad_source_and_never_leaves_a_half_copy(what):
    d = Path(tempfile.mkdtemp(prefix="bak51b_"))
    dest = d / "backups"
    if what == "missing_db":
        src = d / "nope.db"
    elif what == "not_a_database":
        src = d / "x.db"
        src.write_text("this is not sqlite" * 100)
    else:
        full = _seed_scratch_db()
        src = d / "t.db"
        src.write_bytes(full.read_bytes()[:3000])
    r = _backup_cli("--db", str(src), "--dest", str(dest))
    assert r.returncode == 1, (what, r.stdout[-200:])
    assert not [p for p in dest.glob("*.db")]


@pytest.mark.parametrize("what", ["text", "truncated", "missing"], ids=_ID)
def test_verify_only_refuses_a_damaged_or_missing_backup(what):
    d = Path(tempfile.mkdtemp(prefix="bak51c_"))
    f = d / "b.db"
    if what == "text":
        f.write_text("garbage")
    elif what == "truncated":
        f.write_bytes(_seed_scratch_db().read_bytes()[:5000])
    assert _backup_cli("--verify-only", str(f)).returncode == 1


@pytest.mark.xfail(strict=False, reason="ADV51b-B1 `scripts/backup.py --keep 0` (or a negative number) makes the retention cutoff 'now', so the backup the run has JUST made and verified is pruned in the same run, and the script still prints 'Backup complete and verified' and exits 0: the operator ends with no backup. A typo or a cron line with --keep 0 silently destroys every backup. Fix: refuse --keep below 1 (or never prune the file just written)")
@pytest.mark.parametrize("keep", ["0", "-1"], ids=_ID)
def test_b1_a_keep_of_zero_never_deletes_the_backup_it_just_made(keep):
    db = _seed_scratch_db()
    dest = db.parent / "backups"
    r = _backup_cli("--db", str(db), "--dest", str(dest), "--keep", keep)
    assert r.returncode == 1 or len(list(dest.glob("allied_enterprise_*.db"))) == 1, r.stdout[-300:]


# ============================================================ (10) the frontend source: money logic and role gating (read only)

def _frontend_files():
    base = REPO / "frontend" / "src"
    return [p for p in base.rglob("*") if p.suffix in (".ts", ".tsx", ".js", ".jsx") and "node_modules" not in str(p)] if base.exists() else []


def test_the_frontend_never_computes_prices_or_margins_itself():
    files = _frontend_files()
    if not files:
        pytest.skip("no frontend source")
    calc = []
    for p in files:
        t = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"(?:unit_cost|unit_price|total_cost|vendor_total|gross_margin|margin_pct|markup)\s*[*/+\-]\s*[\w.(]|[\w.)]\s*[*/]\s*(?:unit_cost|unit_price|total_cost|1\.064|1\.375)", t):
            line = t[:m.start()].count("\n") + 1
            calc.append((str(p.relative_to(REPO)), line, m.group(0)[:50]))
    assert not calc, calc[:15]


def test_the_frontend_role_checks_near_money_words_are_few_enough_to_review():
    """A role check in the browser is a courtesy, never the control. This lists where the UI branches on a role near a money word so a person can review them."""
    files = _frontend_files()
    if not files:
        pytest.skip("no frontend source")
    risky = []
    for p in files:
        t = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"(isManager|isAdmin|role\s*===?\s*['\"](?:MANAGER|ADMIN)['\"]|canSee\w*Money|sees\w*Money)", t):
            window = t[max(0, m.start() - 200): m.end() + 300]
            if re.search(r"unit_cost|vendor_total|margin|total_cost|price|amount_due|revenue", window, re.I):
                risky.append((str(p.relative_to(REPO)), t[:m.start()].count("\n") + 1))
    print("FRONTEND_ROLE_CHECKS", len(risky), risky[:12])
    assert len(risky) < 200


# ============================================================ (3) the outbound guard and the redaction firewall, newest paths

def _names():
    from app.services.coordination import blind

    m = blind._matcher()
    vend = [v["vendor_name"] for v in m.vendors_cache.values() if v.get("vendor_name")]
    cust = [c["customer_name"] for c in m.customers_cache.values() if c.get("customer_name")]
    if not vend or not cust:
        pytest.skip("no master vendors or customers")
    return vend[0], cust[0]


@pytest.mark.parametrize("fold", ["exact", "upper", "lower", "accent", "spaced", "zero_width", "dotted"], ids=_ID)
def test_a_customer_name_in_any_costume_never_leaves_in_a_vendor_or_forwarder_draft(fold):
    from app.services import outbound_guard

    _, cust = _names()
    forms = {"exact": cust, "upper": cust.upper(), "lower": cust.lower(), "accent": cust.replace("e", "é", 1), "spaced": " ".join(cust), "zero_width": cust[:4] + "​" + cust[4:],
             "dotted": cust.replace(" ", ".")}
    for aud in ("vendor", "forwarder"):
        with pytest.raises(ValueError):
            outbound_guard.enforce({"to": "sales@vendor-example.test", "subject": "Quote", "body": f"This is for {forms[fold]}, please quote.", "_audience": aud})


@pytest.mark.xfail(strict=False, reason="ADV51b-G2 the outbound guard checks ONE direction: `problems()` returns [] unless the draft is vendor-side, so an email to a CUSTOMER that names the vendor ('We will source this from Nibrock, Inc. in China', 'Our supplier is NIBROCK') is allowed, at draft time (agent._propose) and at send time. The blind-shipment rule is both ways (vendor never sees the customer; customer never sees the vendor), and the quote PDF already scrubs vendor names (customer_quote.scrub_problems) but a typed or AI-written mail does not. Fix: for a customer-audience (or unknown external, non-vendor) draft run the same fold-tolerant search for every vendor name/alias/domain/email and refuse it with a plain sentence")
@pytest.mark.parametrize("aud", ["customer", ""], ids=_ID)
def test_g2_a_vendor_name_never_leaves_in_a_customer_draft(aud):
    from app.services import outbound_guard

    vend, _ = _names()
    args = {"to": "buyer@somewhere-example.test", "subject": "Update", "body": f"We will source this from {vend} in China."}
    if aud:
        args["_audience"] = aud
    with pytest.raises(ValueError):
        outbound_guard.enforce(args)


@pytest.mark.parametrize("slip", ["drop_letter", "double_letter", "swap"], ids=_ID)
def test_g1_a_misspelt_customer_name_does_not_slip_into_a_vendor_draft(slip):
    from app.services import outbound_guard

    _, cust = _names()
    base = cust.split(",")[0]
    i = max(3, len(base) // 2)
    said = {"drop_letter": base[:i] + base[i + 1:], "double_letter": base[:i] + base[i] + base[i:], "swap": base[:i] + base[i + 1] + base[i] + base[i + 2:]}[slip]
    with pytest.raises(ValueError):
        outbound_guard.enforce({"to": "sales@vendor-example.test", "subject": "Quote", "body": f"This is for {said}, please quote.", "_audience": "vendor"})


def test_a_vendor_address_makes_the_draft_vendor_side_whatever_it_claims():
    from app.services import outbound_guard
    from app.services.coordination import blind

    _, cust = _names()
    vend_email = next((v["email"] for v in blind._matcher().vendors_cache.values() if v.get("email")), None)
    if not vend_email:
        pytest.skip("no vendor email on the master list")
    for claim in ("", "customer", "internal", "Customer ", None):
        args = {"to": vend_email, "subject": "Quote", "body": f"for {cust}"}
        if claim is not None:
            args["_audience"] = claim
        with pytest.raises(ValueError):
            outbound_guard.enforce(args)


@pytest.mark.parametrize("text", ["Please quote 40 pcs of AR400 plate.", "Drawing rev B attached, heat cert needed.", "Deliver to our warehouse by Friday, PO 9260.", "Thanks, Allied Welding Systems."], ids=_ID)
def test_an_ordinary_vendor_draft_is_not_blocked(text):
    from app.services import outbound_guard

    outbound_guard.enforce({"to": "sales@vendor-example.test", "subject": "Quote request", "body": text, "_audience": "vendor"})


@pytest.mark.parametrize("body", ["Total $4,200.00 for the set.", "our margin is 30%", "price 12.50 each", "markup is 40", "S/O 712345", "sales order number 712345"], ids=_ID)
def test_a_po_email_to_a_vendor_never_carries_allieds_prices_or_sales_order_numbers(body):
    from app.services import outbound_guard

    with pytest.raises(ValueError):
        outbound_guard.enforce_po(body, ["liner plate"], None, "PO 9260")


# ============================================================ (5) payments and tranches: totals exactly 100.00 and to the cent

def test_terms_that_add_to_exactly_one_hundred_are_the_only_ones_accepted():
    from app.services import payments

    for good in ("30/50/20", "50-50", "100", "33.33/33.33/33.34", "10, 20, 30, 40", "25 25 25 25", ["30", "70"], "30%/70%", "0.01/99.99"):
        assert sum(payments.parse_terms(good)) == payments.Decimal("100.00"), good
    for bad in ("", "30/50", "30/50/21", "33.33/33.33/33.33", "100/0", "0/100", "-10/110", "50/50/0", "nan", "inf", "30/50/20/0", "abc", "30//70x", "0.001/99.999", "101", "200/-100", "1/" * 30 + "1", None, "30/70/٣"):
        with pytest.raises(payments.PaymentError):
            payments.parse_terms(bad)


def test_every_split_of_every_total_adds_back_to_the_cent_never_negative():
    import random
    from decimal import Decimal

    from app.services import payments

    rnd = random.Random(51)
    terms = [payments.parse_terms(t) for t in ("30/50/20", "33.33/33.33/33.34", "50/50", "10/10/10/70", "0.01/99.99", "99.99/0.01", "25/25/25/25", "12.5/12.5/75", "1/1/1/1/1/95")]
    totals = [Decimal("0.01"), Decimal("0.02"), Decimal("0.03"), Decimal("1"), Decimal("99999999.99"), Decimal("100"), Decimal("12345.67"), Decimal("0.99")] + [Decimal(rnd.randint(1, 10**10)) / 100 for _ in range(400)]
    for total in totals:
        for pcts in terms:
            parts = payments.split_amount(total, pcts)
            assert sum(parts) == total.quantize(Decimal("0.01")) and all(p >= 0 for p in parts) and len(parts) == len(pcts), (total, pcts)


@pytest.mark.parametrize("amount", ["nan", "inf", "-5", "0", "1e999", "$1,2", "1.000,50", "12,50", "abc", "", None, "9" * 40, "1 000"], ids=_ID)
def test_an_odd_payment_amount_is_a_plain_refusal(amount):
    from app.services import payments

    try:
        got = payments._dec(amount)
    except payments.PaymentError as exc:
        assert exc.args and 400 <= exc.status < 500
        return
    assert got >= 0 and got < payments.Decimal("1e12")


def _po_for_payments(approve=True):
    from tests.test_adversary_round43 import _po

    po, j, v = _po(approve=approve, monday=False)
    return po, j


def test_a_schedule_is_made_once_fires_each_tranche_once_and_a_second_fire_changes_nothing():
    from app.services import payments

    po, j = _po_for_payments()
    s = payments.create_schedule(po["id"], "30/70", BOSS)
    total = sum(payments.Decimal(str(t["amount"])) for t in s["tranches"])
    assert total == payments.Decimal(str(s.get("total") or total))
    a = payments.fire(po["id"], "PO_ISSUED", BOSS)
    b = payments.fire(po["id"], "PO_ISSUED", BOSS)
    assert a and not b, (a, b)
    after = payments.get_for_po(po["id"])
    assert sorted(t["status"] for t in after["tranches"]).count("DUE") <= 1
    try:
        again = payments.create_schedule(po["id"], "50/50", BOSS)
    except payments.PaymentError:
        again = None
    after2 = payments.get_for_po(po["id"])
    assert len(after2["tranches"]) == len(after["tranches"]) and (again is None or len(again["tranches"]) == len(after["tranches"]))


# ============================================================ (4) Sage export cells: formulas, quotes, commas, unicode, long fields, rounding

_FORMULA = ["=1+1", "+1+1", "-1+1", "@SUM(1,2)", "\t=1+1", "\n=1+1", "\r=1+1", " =1+1", "‮=1+1", "=cmd|' /C calc'!A0", "-2+3", "--1", "+cmd", "@A1", "\x00=1+1", " =1+1", "​=1+1", "%=1", "=\"x\""]


@pytest.mark.parametrize("raw", _FORMULA, ids=_ID)
def test_no_exported_text_cell_can_start_a_spreadsheet_formula(raw):
    from app.services import sage_export_service as sx
    from app.services import customer_quote as cq

    for fn in (sx.safe_text, cq._cell):
        out = fn(raw)
        assert not re.match(r"^[=+\-@]", out) or out.startswith("'") or re.fullmatch(r"-?\d+(\.\d+)?", out), (fn.__name__, raw, out)
    out = sx.safe_text(raw)
    assert "\n" not in out and "\r" not in out and "\t" not in out and "\x00" not in out


@pytest.mark.xfail(strict=False, reason="ADV51b-X1 formula text that starts with a NON-BREAKING SPACE, a zero-width character or a full-width/other leading mark is only neutralised if the first visible character is one of = + - @; Excel and LibreOffice strip some leading invisible characters before deciding a cell is a formula, so '\\u00a0=1+1' or '\\u200b=cmd' reaches Sage/Excel as a formula. Fix: after folding, strip leading invisible/format characters (Cf, Zs) and then test the first character")
@pytest.mark.parametrize("raw", [" =1+1", "​=1+1", "﻿=1+1", "⁠@SUM(1)", " +cmd"], ids=_ID)
def test_x1_a_formula_hidden_behind_an_invisible_first_character_is_neutralised(raw):
    from app.services import sage_export_service as sx

    out = sx.safe_text(raw)
    visible = re.sub(r"^[\s ​-‏⁠﻿']+", "", out)
    assert not re.match(r"^[=+\-@]", visible) or out.lstrip().startswith("'"), repr(out)


@pytest.mark.parametrize("text", ["plain", 'a "quoted" word', 'inch mark 3" plate', "comma, semicolon; tab\there", "line\nbreak", "éèü 陈大文 ทดสอบ", "x" * 5000, "='x'", "'", '"', ",", "a,b,c"], ids=_ID)
def test_a_cell_is_one_line_bounded_and_survives_a_csv_round_trip(text):
    import csv

    from app.services import customer_quote as cq
    from app.services import sage_export_service as sx

    cell = sx.safe_text(cq._clean_text(text))
    assert len(cell) <= 201 and "\n" not in cell
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(["a", cell, "z"])
    back = next(csv.reader(io.StringIO(buf.getvalue())))
    assert back == ["a", cell, "z"]


@pytest.mark.parametrize("qty,unit,want_unit,want_amount", [("3", "1.005", "1.01", "3.03"), ("3", "1.004", "1.00", "3.00"), ("0.5", "0.01", "0.01", "0.01"), ("1000000", "4321.0949", "4321.09", "4321090000.00"),
                                                              ("7", "0.005", "0.01", "0.07"), ("2", "19.995", "20.00", "40.00"), ("1", "0", "0.00", "0.00"), ("12", "-3.335", "-3.34", "-40.08")], ids=_ID)
def test_money_lines_round_half_up_and_the_amount_is_the_rounded_unit_times_the_quantity(qty, unit, want_unit, want_amount):
    from decimal import Decimal

    from app.services import sage_export_service as sx

    u, a = sx.money_line(qty, unit)
    assert u == Decimal(want_unit) and a == Decimal(want_amount)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e9", "1e999", "$12.50", "1,5", "N/A", "", None, "١٢", "12", "-12.5", "0.00", "999999999.99"], ids=_ID)
def test_the_export_number_reader_takes_plain_finite_ascii_numbers_only(value):
    from app.services import sage_export_service as sx

    got = sx._dec(value)
    assert got is None or (got.is_finite() and abs(got) < 10**9)
    if value in ("nan", "inf", "-inf", "1e9", "1e999", "$12.50", "1,5", "N/A", "", None, "١٢"):
        assert got is None


@pytest.mark.parametrize("value,ok", [("2026-12-31", True), ("12/31/2026", True), ("12/31/26", True), ("2026-02-29", False), ("2028-02-29", True), ("13/01/2026", False), ("", True), ("x", False), ("0000-00-00", False), ("2026-12-31T23:59:59", True)], ids=_ID)
def test_the_sage_date_is_mm_dd_yy_or_a_plain_refusal(value, ok):
    from app.services import sage_export_service as sx

    try:
        out = sx.sage_date(value)
    except ValueError as exc:
        assert not ok and str(exc)
        return
    assert ok and re.fullmatch(r"\d\d/\d\d/\d\d", out)


# ============================================================ (7) time: the Chicago business day at midnight, DST, month and year ends

@pytest.mark.parametrize("utc,local_day", [("2026-12-31T05:59:59+00:00", "2026-12-30"), ("2026-12-31T06:00:00+00:00", "2026-12-31"), ("2027-01-01T05:59:59+00:00", "2026-12-31"), ("2027-01-01T06:00:00+00:00", "2027-01-01"),
                                           ("2026-03-08T07:59:59+00:00", "2026-03-08"), ("2026-03-08T08:00:00+00:00", "2026-03-08"), ("2026-11-01T05:59:59+00:00", "2026-11-01"), ("2026-11-01T06:00:00+00:00", "2026-11-01"),
                                           ("2026-11-01T07:00:00+00:00", "2026-11-01"), ("2028-02-29T05:59:59+00:00", "2028-02-28"), ("2028-03-01T05:59:59+00:00", "2028-02-29"), ("2026-02-28T23:59:59+00:00", "2026-02-28")], ids=_ID)
def test_the_business_day_follows_chicago_for_the_clock_the_quote_number_and_the_date_helpers(utc, local_day):
    from app.core import clock
    from app.services.coordination import ball

    at = datetime.fromisoformat(utc)
    assert clock.business_date_of(at).isoformat() == local_day
    assert ball._local_date(at) == local_day


@pytest.mark.parametrize("utc,suffix", [("2026-12-01T05:59:00+00:00", "11302026"), ("2026-12-01T06:00:00+00:00", "12012026"), ("2027-01-01T05:59:00+00:00", "12312026"), ("2027-01-01T06:00:00+00:00", "01012027")], ids=_ID)
def test_the_quote_number_uses_the_chicago_day_of_the_sheet(utc, suffix):
    from app.models.db_models import LandedCostSheetDB
    from app.services import customer_quote as cq

    with SessionLocal() as db:
        row = LandedCostSheetDB(lines={"kind": "quote_sheet", "items": []}, created_at=datetime.fromisoformat(utc))
        db.add(row)
        db.commit()
        sid = row.id
    assert cq.reference(sid).startswith(suffix)


@pytest.mark.parametrize("day,add", [("2026-12-31", 1), ("2026-12-31", 2), ("2026-02-27", 1), ("2028-02-28", 1), ("2028-02-29", 1), ("2026-03-06", 1), ("2026-11-27", 1), ("2026-12-24", 1), ("2026-07-02", 1)], ids=_ID)
def test_adding_workdays_crosses_weekends_month_year_and_leap_day(day, add):
    from datetime import date

    from app.services.coordination import workdays

    start = date.fromisoformat(day)
    got = workdays.workdays_after(start, add)
    assert got > start and workdays.is_workday(got) and (got - start).days <= add + 6


# ============================================================ (8) concurrency: two people, one PO

def test_six_people_approving_one_purchase_order_at_once_make_one_number():
    from app.services.coordination import purchase_orders

    po, j = _po_for_payments(approve=False)
    out, errs = [], []
    gate = threading.Barrier(6)

    def go():
        gate.wait()
        try:
            out.append(purchase_orders.approve(po["id"], BOSS))
        except Exception as exc:  # noqa: BLE001
            errs.append(type(exc).__name__)

    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    numbers = {r.get("po_number") for r in out if r.get("po_number")}
    assert len(numbers) == 1 and all(e in ("JobError", "ValueError", "PermissionError") for e in errs), (numbers, errs)
    assert purchase_orders.get(po["id"])["status"] == "APPROVED"


def test_two_purchase_orders_approved_at_once_never_share_a_number():
    from app.services.coordination import purchase_orders

    pos = [_po_for_payments(approve=False)[0] for _ in range(4)]
    out = []
    gate = threading.Barrier(4)

    def go(po):
        gate.wait()
        out.append(purchase_orders.approve(po["id"], BOSS).get("po_number"))

    ts = [threading.Thread(target=go, args=(p,)) for p in pos]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    assert len(out) == 4 and len(set(out)) == 4 and all(out), out


def test_a_cancel_and_an_approve_racing_end_in_one_state():
    from app.services.coordination import purchase_orders

    for _ in range(4):
        po, j = _po_for_payments(approve=False)
        res = {}
        gate = threading.Barrier(2)

        def appr():
            gate.wait()
            try:
                purchase_orders.approve(po["id"], BOSS)
                res["a"] = "ok"
            except Exception as exc:  # noqa: BLE001
                res["a"] = type(exc).__name__

        def canc():
            gate.wait()
            try:
                purchase_orders.cancel(po["id"], "race test", BOSS)
                res["c"] = "ok"
            except Exception as exc:  # noqa: BLE001
                res["c"] = type(exc).__name__

        ts = [threading.Thread(target=appr), threading.Thread(target=canc)]
        [t.start() for t in ts]
        [t.join(90) for t in ts]
        final = purchase_orders.get(po["id"])["status"]
        assert final in ("APPROVED", "CANCELLED") and all(v == "ok" or v in ("JobError", "ValueError") for v in res.values()), (res, final)
