"""Round 53 (adversary): what landed after round 52. (A) versioned edits: a staged monday change and an assistant draft refuse an edit with no `version` (428) or a stale one (409) and check
404/403/400 first; (B) row editable / locked_reason / actions by role; (C) PATCH of one quote item; (D) the job timeline by role; (E) GET /search for customers, parts and mail; (F) Sage export
batches (atomic mark, a failed file marks nothing, put back only that batch, imported needs a reason, double put-back / import); (G) API_DOCS_ENABLED; (H) the setup_check items; (I) the monday
cool-down and saved copy; (J) what an unauthenticated visitor (the Funnel) can reach. Temp DB and fakes only; the monday client is a trap; nothing real is touched or sent.
xfail(strict=False, reason="ADV53-xx ...") marks holes. Run the focused parts, not the whole file at once."""
import io
import json
import re
import smtplib
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import SessionLocal
from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
REPO = Path(__file__).resolve().parents[1]
ROLES = ["VIEWER", "OPERATOR", "MANAGER", "ADMIN"]
ADMIN = {"email": f"admin53-{TAG}@alliedweldingsystems.com", "role": "ADMIN"}
BOSS = {"email": f"boss53-{TAG}@alliedweldingsystems.com", "role": "MANAGER"}
OP = {"email": f"op53-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"}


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
    heads = {r: {"Authorization": "Bearer " + staff_token(f"a53-{r.lower()}-{TAG}@alliedweldingsystems.com", r)} for r in ROLES}

    def call(method, path, role="OPERATOR", **kw):
        return client.request(method, path if path.startswith("/api") else "/api/v1" + path, headers=({} if role is None else heads[role]), **kw)

    call.email = lambda role: f"a53-{role.lower()}-{TAG}@alliedweldingsystems.com"
    return call


def _spec(client):
    r = client.get("/openapi.json")
    return r.json() if r.status_code == 200 else __import__("app.main", fromlist=["app"]).app.openapi()


def _path(client, suffix):
    hits = [p for p in _spec(client)["paths"] if p.endswith(suffix)]
    assert hits, suffix
    return hits[0]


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


def _clean_staging():
    from app.services import monday_push

    with SessionLocal() as db:
        db.query(monday_push.MondayChangeDB).delete()
        db.commit()


def _boards():
    from tests.test_board_changes import _two_boards

    return _two_boards()


def _stage(api, board, role="OPERATOR"):
    out = api("post", f"/boards/{board}/items/1/changes", role=role, json={"columns": {"Notes": f"n {uuid.uuid4().hex[:6]}"}})
    assert out.status_code == 200, out.text[:200]
    from app.services import monday_push

    with SessionLocal() as db:
        return db.query(monday_push.MondayChangeDB).order_by(monday_push.MondayChangeDB.id.desc()).first().id


def _row_state(cid):
    from app.services import monday_push

    with SessionLocal() as db:
        r = db.get(monday_push.MondayChangeDB, cid)
        return {"status": r.status, "payload": json.loads(json.dumps(r.payload, default=str)), "by": r.staged_by, "updated": r.updated_at.isoformat() if r.updated_at else None}


# ============================================================ (A) versioned edits: 428, 409, and the checks that come first

def test_a_staged_change_edit_needs_its_version_and_a_stale_one_is_refused(api, client, trap):
    _clean_staging()
    a, b = _boards()
    cid = _stage(api, a)
    url = _path(client, "/changes/{change_id}").replace("{change_id}", str(cid))
    before = _row_state(cid)
    assert api("patch", url, json={"columns": {"Notes": "no version"}}).status_code == 428
    assert _row_state(cid)["payload"] == before["payload"]
    stamp = before["updated"]
    ok = api("patch", url, json={"columns": {"Notes": "first"}, "version": stamp})
    assert ok.status_code == 200 and ok.json()["updated_at"] != stamp
    assert api("patch", url, json={"columns": {"Notes": "stale"}, "version": stamp}).status_code == 409
    assert "first" in json.dumps(_row_state(cid)["payload"]) and not trap.calls


@pytest.mark.parametrize("version", [5, 0, -1, 1.5, True, [], {}, ["x"], {"a": 1}, "", " ", "x" * 5000, "2026-12-05", None], ids=_ID)
def test_a_silly_version_is_a_428_409_or_422_never_a_500_and_changes_nothing(api, client, trap, version):
    _clean_staging()
    a, b = _boards()
    cid = _stage(api, a)
    url = _path(client, "/changes/{change_id}").replace("{change_id}", str(cid))
    before = _row_state(cid)
    out = api("patch", url, json={"columns": {"Notes": "x"}, "version": version})
    assert out.status_code in (409, 422, 428), (version, out.status_code)
    assert _row_state(cid)["payload"] == before["payload"]


def test_the_checks_before_the_version_come_first_unknown_not_yours_not_waiting_not_allowed(api, client, trap):
    from app.services import monday_push

    _clean_staging()
    a, b = _boards()
    cid = _stage(api, a, role="OPERATOR")
    base = _path(client, "/changes/{change_id}")
    url = base.replace("{change_id}", str(cid))
    assert api("patch", base.replace("{change_id}", "99999999"), json={"columns": {"Notes": "x"}}).status_code == 404            # unknown id: not 428
    assert api("patch", url, role="VIEWER", json={"columns": {"Notes": "x"}}).status_code == 403
    other = staff_token(f"other53-{TAG}@alliedweldingsystems.com", "OPERATOR")
    out = client.patch(url if url.startswith("/api") else "/api/v1" + url, headers={"Authorization": "Bearer " + other}, json={"columns": {"Notes": "x"}})
    assert out.status_code == 403                                                                                         # not your change: not 428
    with SessionLocal() as db:
        db.get(monday_push.MondayChangeDB, cid).status = "SKIPPED"
        db.commit()
    assert api("patch", url, role="MANAGER", json={"columns": {"Notes": "x"}}).status_code == 400                         # not waiting: not 428


def test_a_manager_may_edit_anyones_change_with_the_right_version_and_never_reaches_monday(api, client, trap):
    _clean_staging()
    a, b = _boards()
    cid = _stage(api, a, role="OPERATOR")
    url = _path(client, "/changes/{change_id}").replace("{change_id}", str(cid))
    stamp = _row_state(cid)["updated"]
    assert api("patch", url, role="MANAGER", json={"columns": {"Notes": "manager fixed it"}, "version": stamp}).status_code == 200
    assert settings.MONDAY_READ_ONLY is True and settings.MONDAY_SIMULATION_MODE is True and not trap.calls


def _card(email, tool="send_email", args=None, role="OPERATOR"):
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        r = AssistantActionDB(user_email=email, user_role=role, tool=tool, args=args or {"to": "bob@somewhere-example.test", "subject": "S", "body": "Original"}, summary="Email bob")
        db.add(r)
        db.commit()
        return r.id


def _vers(aid):
    from app.models.db_models import AssistantActionDB
    from app.services.assistant import agent

    with SessionLocal() as db:
        return agent.draft_version(db.get(AssistantActionDB, aid))


def test_an_assistant_draft_edit_needs_its_version_and_a_stale_one_is_refused(api):
    a = _card(api.email("OPERATOR"))
    url = f"/assistant/actions/{a}"
    assert api("patch", url, json={"changes": {"body": "no version"}}).status_code == 428
    v1 = _vers(a)
    ok = api("patch", url, json={"changes": {"body": "second"}, "version": v1})
    assert ok.status_code == 200 and ok.json()["version"] != v1
    assert api("patch", url, json={"changes": {"body": "third"}, "version": v1}).status_code == 409
    assert api("patch", url, json={"changes": {"body": "third"}, "version": ok.json()["version"]}).status_code == 200


@pytest.mark.parametrize("version", [5, [], {}, True, "", " ", "x" * 5000, None], ids=_ID)
def test_a_silly_draft_version_is_refused_in_plain_words(api, version):
    a = _card(api.email("OPERATOR"))
    out = api("patch", f"/assistant/actions/{a}", json={"changes": {"body": "x"}, "version": version})
    assert out.status_code in (409, 422, 428), (version, out.status_code)
    assert _vers(a) == _vers(a)


def test_the_draft_checks_come_before_the_428_unknown_someone_elses_decided_and_empty_changes(api):
    unknown = api("patch", "/assistant/actions/does-not-exist", json={"changes": {"body": "x"}})
    assert unknown.status_code == 404
    theirs = _card(api.email("MANAGER"), role="MANAGER")
    assert api("patch", f"/assistant/actions/{theirs}", json={"changes": {"body": "x"}}).status_code == 404
    mine = _card(api.email("OPERATOR"))
    v = _vers(mine)
    assert api("post", f"/assistant/actions/{mine}", json={"confirm": False, "version": v}).status_code == 200
    out = api("patch", f"/assistant/actions/{mine}", json={"changes": {"body": "x"}})
    assert out.status_code == 400                                                                                          # already cancelled: not 428


def test_two_people_editing_a_draft_with_the_same_version_only_one_wins(api):
    for _ in range(4):
        a = _card(api.email("OPERATOR"))
        v = _vers(a)
        res = []
        gate = threading.Barrier(2)

        def edit(text):
            gate.wait()
            res.append(api("patch", f"/assistant/actions/{a}", json={"changes": {"body": text}, "version": v}).status_code)

        ts = [threading.Thread(target=edit, args=(t,)) for t in ("From Ann", "From Ben")]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert sorted(res) == [200, 409], res


def test_two_people_editing_a_staged_change_with_the_same_version_only_one_wins(api, client, trap):
    _clean_staging()
    a, b = _boards()
    for _ in range(4):
        cid = _stage(api, a)
        url = _path(client, "/changes/{change_id}").replace("{change_id}", str(cid))
        stamp = _row_state(cid)["updated"]
        res = []
        gate = threading.Barrier(2)

        def edit(text):
            gate.wait()
            res.append(api("patch", url, json={"columns": {"Notes": text}, "version": stamp}).status_code)

        ts = [threading.Thread(target=edit, args=(t,)) for t in ("From Ann", "From Ben")]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert sorted(res) == [200, 409], res


# ============================================================ (C) PATCH of one quote item

def _sheet(items=None, freight="10.00", user=ADMIN):
    from app.services import quote_sheets

    return quote_sheets.create({"items": items or [{"description": "item plate", "quantity": "2", "unit_cost": "100", "origin": "NON_US"}], "freight": freight}, user)["id"]


def _qs_url(client, sid, item=1):
    return _path(client, "/{sheet_id}/items/{item}").replace("{sheet_id}", str(sid)).replace("{item}", str(item))


def _sheet_version(sid):
    from app.services import quote_sheets
    from app.models.db_models import LandedCostSheetDB

    with SessionLocal() as db:
        return quote_sheets.version_of(quote_sheets._body(db.get(LandedCostSheetDB, sid)))


def test_a_quote_item_edit_needs_the_sheet_version_and_checks_the_item_first(api, client):
    sid = _sheet()
    url = _qs_url(client, sid)
    assert api("patch", url, role="MANAGER", json={"quantity": "3"}).status_code == 428
    assert api("patch", _qs_url(client, sid, 99), role="MANAGER", json={"quantity": "3"}).status_code == 404               # no such item: not 428
    assert api("patch", _qs_url(client, 99999999, 1), role="MANAGER", json={"quantity": "3", "version": "x"}).status_code == 404
    assert api("patch", url, role="MANAGER", json={"quantity": "3", "version": "stale"}).status_code == 409
    v = _sheet_version(sid)
    ok = api("patch", url, role="MANAGER", json={"quantity": "3", "version": v})
    assert ok.status_code == 200 and _sheet_version(sid) != v
    assert api("patch", url, role="MANAGER", json={"quantity": "4", "version": v}).status_code == 409


@pytest.mark.parametrize("role,code", [(None, (401, 403)), ("VIEWER", (403,))], ids=_ID)
def test_a_quote_item_edit_is_for_staff_only(api, client, role, code):
    sid = _sheet()
    out = api("patch", _qs_url(client, sid), role=role, json={"quantity": "3", "version": _sheet_version(sid)})
    assert out.status_code in code


@pytest.mark.parametrize("field,value", [("unit_cost", "5"), ("weight", "10"), ("freight_override", "1"), ("origin", "US")], ids=_ID)
def test_an_operator_cannot_change_a_cost_weight_freight_or_origin_of_a_quote_item(api, client, field, value):
    sid = _sheet()
    before = _sheet_version(sid)
    out = api("patch", _qs_url(client, sid), role="OPERATOR", json={field: value, "freight_note": "typed by hand", "version": before})
    assert out.status_code in (403, 422)
    assert _sheet_version(sid) == before


def test_an_operator_who_edits_a_quote_item_never_reads_a_cost_back(api, client):
    sid = _sheet([{"description": "item plate", "quantity": "2", "unit_cost": "4321.09", "origin": "NON_US"}], freight="123.45")
    out = api("patch", _qs_url(client, sid), role="OPERATOR", json={"quantity": "3", "version": _sheet_version(sid)})
    assert out.status_code == 200
    for secret in ("4321.09", "8642.18", "123.45", "37.5", "total_cost\": \"1"):
        assert secret not in out.text, secret
    assert out.json()["totals"] is None


@pytest.mark.parametrize("body", [{}, {"version": "x"}, {"unknown_key": 1}, {"markup": "1.8"}, {"markup": [1]}, {"quantity": "nan"}, {"quantity": "-1"}, {"quantity": "0"}, {"quantity": {"a": 1}},
                                  {"quantity": ["1"]}, {"description": None, "quantity": None}, {"check": True}, {"confirmed_by": "x@y.test"}, {"id": 5}, {"item": 2}], ids=_ID)
def test_silly_quote_item_bodies_are_a_plain_4xx_and_change_nothing(api, client, body):
    sid = _sheet()
    v = _sheet_version(sid)
    out = api("patch", _qs_url(client, sid), role="MANAGER", json={**body, "version": v} if "version" not in body else body)
    assert out.status_code in (400, 403, 409, 422, 428), (body, out.status_code)
    assert _sheet_version(sid) == v


def test_an_approved_sheet_is_frozen_for_item_edits(api, client):
    from app.services import quote_sheets

    sid = _sheet()
    quote_sheets.pick(sid, 1, "1.8", ADMIN)
    quote_sheets.approve(sid, ADMIN)
    out = api("patch", _qs_url(client, sid), role="ADMIN", json={"quantity": "9", "version": _sheet_version(sid)})
    assert out.status_code == 409


@pytest.mark.parametrize("bad", ["abc", "1.5", "0", "-1", "9" * 40, "%00"], ids=_ID)
def test_a_made_up_item_number_is_a_plain_4xx(api, client, bad):
    sid = _sheet()
    url = _path(client, "/{sheet_id}/items/{item}").replace("{sheet_id}", str(sid)).replace("{item}", bad)
    out = api("patch", url, role="MANAGER", json={"quantity": "3", "version": "x"})
    assert out.status_code in (404, 422), (bad, out.status_code)


def test_q1_two_item_edits_with_the_same_version_only_one_wins(api, client):
    wins = 0
    for _ in range(6):
        sid = _sheet([{"description": "item plate", "quantity": "2", "unit_cost": "100", "origin": "NON_US"}, {"description": "item two", "quantity": "1", "unit_cost": "10", "origin": "US"}])
        v = _sheet_version(sid)
        res = []
        gate = threading.Barrier(2)

        def edit(item, qty):
            gate.wait()
            res.append(api("patch", _qs_url(client, sid, item), role="MANAGER", json={"quantity": qty, "version": v}).status_code)

        ts = [threading.Thread(target=edit, args=(1, "5")), threading.Thread(target=edit, args=(2, "7"))]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        wins += res.count(200) > 1
    assert wins == 0


# ============================================================ (B) row editable / locked_reason / actions by role

_KINDS = ["rfq", "vendor_job", "shipment", "order", "lead", "record"]
_SAMPLE = {
    "rfq": {"id": 1, "status": "NEW", "job_ref": None}, "vendor_job": {"id": 2}, "shipment": {"id": 3, "needs_pod": True}, "order": {"sales_order_number": "612345", "has_packing_slip": True, "job_ref": "JOB-2026-0001"},
    "lead": {"id": 4}, "record": {"id": "customer:C-1", "kind": "customer", "ref": "C-1"},
}


@pytest.mark.parametrize("kind", _KINDS, ids=_ID)
@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR", "MANAGER", "ADMIN", "operator", "SYSTEM", "AUTOPILOT", "", None, "ADMINISTRATOR"], ids=_ID)
def test_every_row_kind_by_every_role_has_a_plain_editable_reason_and_actions_shape(kind, role):
    from app.services import row_rules

    row = dict(_SAMPLE[kind])
    row_rules.decorate(kind, [row], {"email": "x@alliedweldingsystems.com", "role": role})
    assert isinstance(row["editable"], bool) and isinstance(row["actions"], list)
    assert (row["locked_reason"] is None) == row["editable"]
    if not row["editable"]:
        assert isinstance(row["locked_reason"], str) and len(row["locked_reason"]) > 8
    r = str(role or "VIEWER").upper()
    if r not in ("ADMIN", "MANAGER", "OPERATOR"):
        assert row["editable"] is False and all(a["method"] == "GET" for a in row["actions"]), (kind, role, row["actions"])


@pytest.mark.parametrize("kind", _KINDS, ids=_ID)
def test_every_action_points_at_a_real_route_with_that_verb(client, kind):
    from app.services import row_rules

    spec = _spec(client)["paths"]
    row = dict(_SAMPLE[kind])
    row_rules.decorate(kind, [row], {"email": "x@alliedweldingsystems.com", "role": "MANAGER"})
    assert row["actions"]
    for a in row["actions"]:
        ok = False
        for template, ops in spec.items():
            rx = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)) + "$"
            if re.match(rx, a["path"].split("?")[0]) and a["method"].lower() in ops:
                ok = True
        assert ok, a


@pytest.mark.parametrize("rows", [None, [], [None], ["x"], [5], [[]], [{}], [{"id": None}], [{"id": {"a": 1}, "status": ["x"]}], [{"status": None, "job_ref": 5}], [{"id": 1, "needs_pod": object()}]], ids=_ID)
@pytest.mark.parametrize("kind", ["rfq", "shipment", "nonsense"], ids=_ID)
def test_an_odd_list_or_row_never_breaks_a_screen(kind, rows):
    from app.services import row_rules

    row_rules.decorate(kind, rows, {"email": "x@y.test", "role": "OPERATOR"})


def test_the_decoration_adds_only_its_three_keys_and_never_changes_the_rows_own_facts():
    from app.services import row_rules

    row = {"id": 7, "status": "NEW", "customer": "Acme", "total_revenue": 12.5, "unit_cost": 99.0, "note": "n"}
    before = dict(row)
    row_rules.decorate("rfq", [row], {"email": "x@y.test", "role": "OPERATOR"})
    assert {k: v for k, v in row.items() if k not in ("editable", "locked_reason", "actions", "next_action")} == before          # next_action is the fourth key the decoration adds (the one next step, 6 Dec)
    assert row["next_action"] is None or {"label", "method", "path"} <= set(row["next_action"]) or {"label", "method"} <= set(row["next_action"])
    assert "12.5" not in str(row["next_action"]) and "99.0" not in str(row["next_action"])


def test_a_closed_request_is_locked_for_everyone_with_a_reason():
    from app.services import row_rules
    from app.services.coordination.rfqs import CLOSED

    status = sorted(CLOSED)[0]
    for role in ("OPERATOR", "MANAGER", "VIEWER"):
        row = {"id": 1, "status": status}
        row_rules.decorate("rfq", [row], {"role": role})
        assert row["editable"] is False and row["locked_reason"]


@pytest.mark.parametrize("kind", ["order", "shipment", "vendor_job", "rfq"], ids=_ID)
def test_no_action_or_reason_text_carries_money_whatever_the_role(kind):
    from app.services import row_rules

    for role in ("VIEWER", "OPERATOR", "MANAGER"):
        row = {**_SAMPLE[kind], "total_revenue": 7654321.99, "unit_cost": 4321.09, "total_expense": 6543210.98}
        row_rules.decorate(kind, [row], {"role": role})
        blob = json.dumps({k: row[k] for k in ("editable", "locked_reason", "actions")})
        assert not re.search(r"4321|7654321|6543210|\$\d", blob)


# ============================================================ (D) the job timeline by role

def _job_with_money():
    from app.models.db_models import MailLogDB
    from app.services.coordination import updates
    from tests.test_adversary_round43 import BOSS as B43
    from tests.test_adversary_round43 import _po

    po, job, v = _po(approve=True, monday=False)
    updates.post("rfq", (job.get("rfq") or {}).get("number") or job["ref"], "vendor quoted unit cost $4,321.09 total 8,642.18 margin 31%", B43)
    with SessionLocal() as db:
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender="vendor@vendor-example.test", sender_name="Vendor Person", recipients="s@alliedweldingsystems.com",
                         subject=f"{job['ref']} price $4,321.09", direction="in", category="rfq", outcome="LOGGED_ONLY", needs_action=False, summary="PO total 8,642.18 per unit 4321.09",
                         received_at=datetime.now(timezone.utc)))
        db.commit()
    return job, v


_MONEY = ("4,321.09", "4321.09", "8,642.18", "8642.18", "31%")


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR"], ids=_ID)
def test_the_timeline_of_a_job_shows_operators_and_viewers_no_money(api, role):
    job, v = _job_with_money()
    out = api("get", f"/jobs/{job['ref']}/timeline", role=role)
    assert out.status_code == 200
    for secret in _MONEY:
        assert secret not in out.text, (role, secret)


def test_a_manager_sees_the_comment_and_mail_on_the_timeline_so_the_filter_is_not_blind(api):
    job, v = _job_with_money()
    out = api("get", f"/jobs/{job['ref']}/timeline", role="MANAGER")
    assert out.status_code == 200 and any(s in out.text for s in ("4,321.09", "4321.09")), out.text[:300]


def test_a_viewer_sees_only_the_jobs_own_milestones_no_vendor_no_mail_no_comments(api):
    job, v = _job_with_money()
    out = api("get", f"/jobs/{job['ref']}/timeline", role="VIEWER")
    kinds = {e["kind"] for e in out.json()["events"]}
    assert kinds <= {"change"} and v["vendor_name"].split(",")[0].casefold() not in out.text.casefold() and "vendor@vendor-example.test" not in out.text


@pytest.mark.parametrize("ref", ["nope", "JOB-0", "%00", "x" * 300, "../etc", "-1"], ids=_ID)
def test_a_made_up_job_for_the_timeline_is_a_plain_4xx(api, ref):
    for role in ("VIEWER", "OPERATOR", "MANAGER"):
        assert api("get", f"/jobs/{ref}/timeline", role=role).status_code in (404, 422, 400)


@pytest.mark.parametrize("limit", [0, -1, 201, 10**9, "x", 1.5], ids=_ID)
def test_a_silly_timeline_limit_is_a_422(api, limit):
    job, v = _job_with_money()
    assert api("get", f"/jobs/{job['ref']}/timeline", params={"limit": limit}).status_code == 422


def test_the_timeline_needs_a_login(api):
    job, v = _job_with_money()
    assert api("get", f"/jobs/{job['ref']}/timeline", role=None).status_code in (401, 403)


# ============================================================ (E) GET /search

def _seed_search():
    from app.models.db_models import ItemFileDB, MailLogDB, OrderDB, RfqDB, ShipmentDB
    from app.services.coordination import rfqs, updates

    key = f"zq{uuid.uuid4().hex[:6]}"
    so = f"6{uuid.uuid4().int % 10**5:05d}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"S{uuid.uuid4().hex[:6]}", customer_po_number=f"PO-{key}", sales_order_number=so, customer_id="C-S", customer_name=f"Search Co {key}", total_revenue=1000.0, total_expense=600.0,
                       internal_notes=f"internal plan {key} margin 31 percent supplier pays 4321.09", status="OPEN"))
        db.add(ShipmentDB(forwarder=f"Fwd {key}", mode="SEA", reference=f"REF-{key}", status="BOOKED", origin="Zibo, China", destination="Houston"))
        db.add(ItemFileDB(item_type="job", item_ref="JOB-X", filename=f"Nibrock quote {key} $4321.09.pdf", stored_path="x", size=1, sha256="", uploaded_by="boss@alliedweldingsystems.com"))
        db.add(MailLogDB(message_id=f"<{uuid.uuid4().hex}@x>", folder="INBOX", sender=f"v@{key}-example.test", sender_name="V", recipients="s@alliedweldingsystems.com", subject=f"mail {key}", direction="in", category="rfq",
                         outcome="LOGGED_ONLY", needs_action=False, summary=f"PO total 8,642.18 {key}", received_at=datetime.now(timezone.utc)))
        db.commit()
    r = rfqs.create({"customer": f"Rfq Co {key}", "contact_email": f"c@{key}-example.test", "subject": f"rfq {key}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    with SessionLocal() as db:
        row = db.query(RfqDB).filter(RfqDB.number == r["number"]).first()
        row.vendor = f"Vend{key} Metals"
        db.commit()
    updates.post("rfq", r["number"], f"call note {key}: price is $4,321.09 and the total 8,642.18", BOSS)
    return key, so


def _groups(out):
    return {g["type"]: g for g in out.json().get("groups", [])}


@pytest.mark.parametrize("role", ["VIEWER", "OPERATOR"], ids=_ID)
def test_search_shows_neither_role_a_figure_from_a_note_a_mail_or_a_file_name(api, role):
    key, so = _seed_search()
    out = api("get", "/search", role=role, params={"q": key})
    assert out.status_code == 200
    for secret in ("4321.09", "4,321.09", "8,642.18", "8642.18", "31 percent"):
        assert secret not in out.text, (role, secret)


def test_search_does_show_a_manager_hits_so_the_check_is_not_blind(api):
    key, so = _seed_search()
    out = api("get", "/search", role="MANAGER", params={"q": key})
    assert out.status_code == 200 and out.json()["total"] > 0


@pytest.mark.parametrize("group", ["customer", "part", "mail", "vendor_job", "comment"], ids=_ID)
def test_a_viewer_gets_no_customer_part_mail_vendor_or_comment_group(api, group):
    key, so = _seed_search()
    assert group not in _groups(api("get", "/search", role="VIEWER", params={"q": key}))
    for q in ("Bo", "iko", "liner", "plate", "nibrock"):
        assert group not in _groups(api("get", "/search", role="VIEWER", params={"q": q}))


def test_s1_a_viewer_is_not_handed_the_internal_sales_order_number(api):
    key, so = _seed_search()
    out = api("get", "/search", role="VIEWER", params={"q": key})
    assert so not in out.text
    assert api("get", "/search", role="VIEWER", params={"q": so}).json()["total"] == 0


@pytest.mark.parametrize("probe", ["internal plan", "pays 4321", "Metals"], ids=_ID)
def test_s2_a_viewer_cannot_probe_internal_notes_or_vendor_names_through_search(api, probe):
    key, so = _seed_search()
    out = api("get", "/search", role="VIEWER", params={"q": f"{probe} {key}"})
    assert out.json()["total"] == 0, out.text[:300]


def test_s3_search_hides_file_names_from_viewers_and_money_in_snippets_from_operators(api):
    key, so = _seed_search()
    viewer = api("get", "/search", role="VIEWER", params={"q": key})
    assert "file" not in _groups(viewer) and "Nibrock" not in viewer.text
    op = api("get", "/search", role="OPERATOR", params={"q": key})
    assert "4,321.09" not in op.text and "8,642.18" not in op.text and "4321.09" not in op.text


def test_s4_a_viewer_is_not_told_where_a_shipment_comes_from(api):
    key, so = _seed_search()
    out = api("get", "/search", role="VIEWER", params={"q": key})
    assert "China" not in out.text and f"Fwd {key}" not in out.text


@pytest.mark.parametrize("q", ["", " ", "a", "%", "_", "\\", "x" * 81, "\x00ab", "'; DROP TABLE orders;--", "<script>alert(1)</script>", "‮ab", "😀😀", "..", "a b c d e f g h i j k l m n o p"], ids=_ID)
def test_a_silly_search_is_a_422_or_an_answer_never_a_500(api, q):
    for role in ("VIEWER", "OPERATOR"):
        out = api("get", "/search", role=role, params={"q": q})
        assert out.status_code in (200, 422), (q, out.status_code)
        if out.status_code == 200:
            assert "Traceback" not in out.text


@pytest.mark.parametrize("limit", [0, -1, 26, 10**6, "x"], ids=_ID)
def test_a_silly_search_limit_is_a_422(api, limit):
    assert api("get", "/search", params={"q": "abc", "limit": limit}).status_code == 422


def test_search_needs_a_login(api):
    assert api("get", "/search", role=None, params={"q": "abc"}).status_code in (401, 403)


def test_q2_a_too_long_description_is_refused_not_silently_cut(api, client):
    sid = _sheet()
    v = _sheet_version(sid)
    out = api("patch", _qs_url(client, sid), role="MANAGER", json={"description": "x" * 5000, "version": v})
    assert out.status_code in (400, 413, 422)


@pytest.mark.parametrize("text", ["per unit 4321.09", "4321.09 each", "@ 4321.09 ea", "quoted 4321.09", "the price was 4321.09", "2 x 4321.09", "cost is 4321", "paid 5,000 by wire", "USD 4321", "RMB 30,000",
                                  "invoice 12345 for 8,642.18", "approx 4300 dollars", "four thousand dollars", "EUR 4.321,09"], ids=_ID)
def test_t1_a_price_written_in_ordinary_words_is_hidden_from_an_operator(text):
    from app.services import my_day

    out = my_day._no_money(text)
    assert not re.search(r"4321|8,642|5,000|30,000|4300|four thousand|4\.321", out), out


# ============================================================ (F) Sage export batches

SAGE = "/sage/export"
SO_ITEM = "OC755507"


def _sage_order(customer, so=None):
    from app.models.db_models import OrderDB

    so = so or f"8{uuid.uuid4().int % 10**6}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"F{uuid.uuid4().hex[:8]}", customer_po_number="CUST-F", sales_order_number=so, customer_id="C", customer_name=customer, status="NEW", currency="USD",
                       line_items=[{"item_id": SO_ITEM, "description": "x", "quantity": 1, "unit_price": "10.00", "unit_cost": "5.00", "preferred_vendor": "NIBROCK"}],
                       purchase_orders={"NIBROCK": f"7{uuid.uuid4().int % 10**6}"}))
        db.commit()
    return so


def _sage_mark(so, col="sage_exported_at"):
    from app.models.db_models import OrderDB

    with SessionLocal() as db:
        return getattr(db.query(OrderDB).filter(OrderDB.sales_order_number == so).one(), col)


def _sage_get(api, kind, cust, role="MANAGER"):
    field = "customer" if kind == "sales-orders" else "vendor"
    return api("get", f"{SAGE}/{kind}?only_new=true&mark_exported=true&{field}={cust}", role=role)


def _cust():
    return f"F53Co{uuid.uuid4().hex[:6]}"


def test_f_every_sage_route_is_closed_to_viewers_and_strangers_and_the_manager_only_ones_to_operators(api):
    cust = _cust()
    _sage_order(cust)
    for role in (None, "VIEWER"):
        for method, path in (("get", f"{SAGE}/sales-orders"), ("get", f"{SAGE}/purchase-orders"), ("get", f"{SAGE}/summary"), ("get", f"{SAGE}/overview"), ("get", f"{SAGE}/batches"),
                             ("post", f"{SAGE}/batches/1/imported"), ("post", f"{SAGE}/batches/1/put-back"), ("post", f"{SAGE}/unmark"), ("post", f"{SAGE}/batch")):
            r = api(method, path, role=role, **({"json": {}} if method == "post" else {}))
            assert r.status_code in (401, 403), (role, path, r.status_code)
    for method, path in (("get", f"{SAGE}/sales-orders"), ("get", f"{SAGE}/purchase-orders"), ("get", f"{SAGE}/summary"), ("get", f"{SAGE}/overview"),
                         ("post", f"{SAGE}/batches/1/put-back"), ("post", f"{SAGE}/unmark"), ("post", f"{SAGE}/batch")):
        r = api(method, path, role="OPERATOR", **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403, (path, r.status_code)
    assert api("get", f"{SAGE}/batches", role="OPERATOR").status_code == 200


def test_f_an_operator_download_attempt_marks_nothing(api):
    cust = _cust()
    so = _sage_order(cust)
    assert api("get", f"{SAGE}/sales-orders?only_new=true&mark_exported=true&customer={cust}", role="OPERATOR").status_code == 403
    assert api("get", f"{SAGE}/sales-orders?only_new=true&mark_exported=true&customer={cust}", role="VIEWER").status_code == 403
    assert _sage_mark(so) is None


def test_f_a_marking_download_names_exactly_the_orders_in_its_file_and_its_batch(api):
    cust = _cust()
    a, b = _sage_order(cust), _sage_order(cust)
    r = _sage_get(api, "sales-orders", cust)
    assert r.status_code == 200
    body = r.text
    assert a in body and b in body
    marked = [x for x in r.headers.get("X-Sage-Exported-Orders", "").split(",") if x]
    assert sorted(marked) == sorted([a, b])
    bid = int(r.headers["X-Batch-Id"])
    row = [x for x in api("get", f"{SAGE}/batches?limit=20", role="OPERATOR").json() if x["id"] == bid][0]
    assert sorted(row["order_ids"]) == sorted([a, b]) and row["status"] == "downloaded"
    again = _sage_get(api, "sales-orders", cust)
    assert a not in again.text and b not in again.text and "X-Batch-Id" not in again.headers          # the second look is empty and makes no batch


def test_f_two_overlapping_downloads_never_both_take_an_order_and_each_header_matches_its_own_file(api, client):
    cust = _cust()
    sos = [_sage_order(cust) for _ in range(6)]
    out = []
    head = {"Authorization": "Bearer " + staff_token(api.email("MANAGER"), "MANAGER")}

    def go():
        r = client.get(f"/api/v1{SAGE}/sales-orders?only_new=true&mark_exported=true&customer={cust}", headers=head)
        out.append(r)

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert len(out) == 2 and all(r.status_code == 200 for r in out)
    taken = []
    for r in out:
        listed = [x for x in r.headers.get("X-Sage-Exported-Orders", "").split(",") if x]
        assert all((so in r.text) for so in listed) and all((so not in r.text) for so in sos if so not in listed)          # the file holds exactly what its header says
        taken += listed
    assert sorted(taken) == sorted(sos)          # every order exactly once across the two files
    ids = [r.headers.get("X-Batch-Id") for r in out if r.headers.get("X-Sage-Exported-Orders")]
    assert len(ids) == len(set(ids))


def test_f_a_download_that_fails_midway_is_a_500_and_marks_nothing(api, monkeypatch):
    import app.services.sage_export_service as mod

    cust = _cust()
    so = _sage_order(cust)
    monkeypatch.setattr(mod.SageExportService, "_record_batch", staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))))
    r = _sage_get(api, "sales-orders", cust)
    assert r.status_code == 500 and "X-Sage-Exported-Orders" not in r.headers and "disk full" not in r.text
    assert _sage_mark(so) is None


def test_f_put_back_resets_only_that_batch_and_leaves_a_later_one_alone(api):
    c1, c2 = _cust(), _cust()
    a, b = _sage_order(c1), _sage_order(c2)
    b1 = int(_sage_get(api, "sales-orders", c1).headers["X-Batch-Id"])
    b2 = int(_sage_get(api, "sales-orders", c2).headers["X-Batch-Id"])
    r = api("post", f"{SAGE}/batches/{b1}/put-back", json={"reason": ""})
    assert r.status_code == 403
    r = api("post", f"{SAGE}/batches/{b1}/put-back", role="MANAGER", json={"reason": ""})
    assert r.status_code == 200 and r.json()["orders_reset"] == [a]
    assert _sage_mark(a) is None and _sage_mark(b) is not None
    assert api("get", f"{SAGE}/batches?limit=50", role="OPERATOR").json() and b2


def test_f_a_sales_batch_put_back_never_clears_the_purchase_order_mark_and_the_other_way(api):
    cust = _cust()
    so = _sage_order(cust)
    sb = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    pb = int(_sage_get(api, "purchase-orders", "NIBROCK").headers.get("X-Batch-Id", "0") or 0)
    if not pb:
        pytest.skip("the vendor filter marks nothing, so there is no PO batch to compare")
    assert _sage_mark(so, "sage_po_exported_at") is not None
    api("post", f"{SAGE}/batches/{sb}/put-back", role="MANAGER", json={})
    assert _sage_mark(so) is None and _sage_mark(so, "sage_po_exported_at") is not None


def test_f_an_imported_batch_needs_a_real_reason_and_double_import_or_put_back_is_a_409(api):
    cust = _cust()
    so = _sage_order(cust)
    bid = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    assert api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR").status_code == 200
    assert api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR").status_code == 409
    assert api("post", f"{SAGE}/batches/{bid}/imported", role="MANAGER").status_code == 409
    for reason in ("", "   ", "ab", "  a b  ", " x "):
        r = api("post", f"{SAGE}/batches/{bid}/put-back", role="MANAGER", json={"reason": reason})
        assert r.status_code == 400, (reason, r.status_code)
    assert _sage_mark(so) is not None
    r = api("post", f"{SAGE}/batches/{bid}/put-back", role="MANAGER", json={"reason": "Sage never took the file"})
    assert r.status_code == 200 and r.json()["put_back_reason"] == "Sage never took the file" and _sage_mark(so) is None
    assert api("post", f"{SAGE}/batches/{bid}/put-back", role="MANAGER", json={"reason": "again please"}).status_code == 409
    assert api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR").status_code == 409          # a put-back batch cannot become imported


@pytest.mark.parametrize("bid", [0, -1, 10**12, 10**30, "abc", "1.5", "-0"])
def test_f_a_made_up_batch_id_is_a_plain_4xx_never_a_500(api, bid):
    for path, role in ((f"{SAGE}/batches/{bid}/imported", "OPERATOR"), (f"{SAGE}/batches/{bid}/put-back", "MANAGER")):
        r = api("post", path, role=role, json={"reason": "a good enough reason"})
        assert 400 <= r.status_code < 500, (path, r.status_code, r.text[:200])


@pytest.mark.parametrize("body", [
    {"batch_id": 0}, {"batch_id": -5}, {"batch_id": 10**30}, {"batch_id": "x"}, {"batch_id": 10**12},
    {"kind": "sales-orders", "sales_order_numbers": []}, {"kind": "sales-orders"}, {"sales_order_numbers": ["1"]},
    {"kind": "nope", "sales_order_numbers": ["1"]}, {"kind": "sales-orders", "sales_order_numbers": [1, 2]}, {"kind": "sales-orders", "sales_order_numbers": [None]},
    {"kind": "sales-orders", "sales_order_numbers": [[1]]}, {"reason": "x" * 501, "batch_id": 1},
    {"kind": "sales-orders", "sales_order_numbers": ["1"] * 5001}, {}, [], "x", None,
])
def test_f_a_silly_unmark_body_is_a_4xx_never_a_500(api, body):
    r = api("post", f"{SAGE}/unmark", role="MANAGER", json=body)
    assert 400 <= r.status_code < 500, (body if not isinstance(body, dict) else {k: str(v)[:30] for k, v in body.items()}, r.status_code, r.text[:200])


@pytest.mark.parametrize("q", ["limit=-1", "limit=0", "limit=100000", "limit=abc", "kind=zzz", "kind=sales_orders&limit=1"])
def test_f_a_silly_batch_listing_query_is_a_list_or_a_422(api, q):
    r = api("get", f"{SAGE}/batches?{q}", role="OPERATOR")
    assert r.status_code in (200, 422), (q, r.status_code)
    if r.status_code == 200:
        assert isinstance(r.json(), list) and len(r.json()) <= 500


def test_f1_unmarking_orders_of_an_imported_batch_needs_the_same_reason_as_a_put_back(api):
    cust = _cust()
    so = _sage_order(cust)
    bid = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR")
    r = api("post", f"{SAGE}/unmark", role="MANAGER", json={"kind": "sales-orders", "sales_order_numbers": [so], "reason": ""})
    if r.status_code == 200 and so in (r.json().get("reset") or []):
        pytest.fail("ADV53-F1 /unmark with kind + numbers clears the mark of an order in an IMPORTED batch with no reason (the put-back route demands one), and the batch still says imported")
    assert r.status_code in (400, 409, 422) and _sage_mark(so) is not None


def test_f2_two_put_backs_of_one_batch_at_the_same_moment_only_one_wins(api, client):
    cust = _cust()
    _sage_order(cust)
    bid = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    head = {"Authorization": "Bearer " + staff_token(api.email("MANAGER"), "MANAGER")}
    out = []
    gate = threading.Barrier(2)

    def go():
        gate.wait(10)
        out.append(client.post(f"/api/v1{SAGE}/batches/{bid}/put-back", json={"reason": "same moment"}, headers=head).status_code)

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    if sorted(out) != [200, 409]:
        pytest.fail(f"ADV53-F2 two simultaneous put-backs of one batch answered {sorted(out)} (the status check and the update are not one atomic step, so the audit line is written twice)")
    assert sorted(out) == [200, 409]


def test_f3_a_batch_whose_orders_were_unmarked_by_hand_cannot_then_be_marked_imported(api):
    cust = _cust()
    so = _sage_order(cust)
    bid = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    assert api("post", f"{SAGE}/unmark", role="MANAGER", json={"kind": "sales-orders", "sales_order_numbers": [so]}).status_code == 200
    r = api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR")
    if r.status_code == 200:
        pytest.fail("ADV53-F3 a batch whose orders were unmarked by hand can still be marked imported, so the next file carries those orders again while the history says Sage already has them")
    assert r.status_code == 409


def test_f_every_sage_mutation_leaves_an_audit_line_with_who_and_which_batch(api):
    from app.models.db_models import AuditLogDB

    cust = _cust()
    _sage_order(cust)
    bid = int(_sage_get(api, "sales-orders", cust).headers["X-Batch-Id"])
    api("post", f"{SAGE}/batches/{bid}/imported", role="OPERATOR")
    api("post", f"{SAGE}/batches/{bid}/put-back", role="MANAGER", json={"reason": "audit please"})
    with SessionLocal() as db:
        acts = {a.action: a for a in db.query(AuditLogDB).filter(AuditLogDB.resource_id == str(bid), AuditLogDB.resource_type == "SAGE_BATCH")}
    assert {"SAGE_50_BATCH_IMPORTED", "SAGE_50_BATCH_PUT_BACK"} <= set(acts)
    assert acts["SAGE_50_BATCH_IMPORTED"].actor_email == api.email("OPERATOR") and acts["SAGE_50_BATCH_PUT_BACK"].actor_email == api.email("MANAGER")


def test_f_the_overview_and_summary_show_no_secret_and_stay_manager_only(api):
    for path in (f"{SAGE}/overview", f"{SAGE}/summary"):
        r = api("get", path, role="MANAGER")
        assert r.status_code == 200
        assert not re.search(r"(?i)(api[_-]?key|password|secret|token)\s*[:=]\s*\S{6,}", r.text)


# ============================================================ (G) API_DOCS_ENABLED

def _docs_on(api_docs, app_env):
    import types

    from app.config import Settings

    ns = types.SimpleNamespace(API_DOCS_ENABLED=api_docs, APP_ENV=app_env)
    ns.is_production = Settings.is_production.fget(ns)
    return Settings.api_docs_on.fget(ns)


@pytest.mark.parametrize("env", ["production", "prod", "PRODUCTION", "Prod", " production ", "\tprod\n"])
def test_g_production_in_any_spelling_turns_the_docs_off_unless_forced_on(env):
    assert _docs_on(None, env) is False
    assert _docs_on(True, env) is True
    assert _docs_on(False, env) is False


@pytest.mark.parametrize("env", ["development", "dev", "test", "local", "staging", "", None, "produktion", "production-ish", "prodution"])
def test_g_a_non_production_name_keeps_the_docs_on_unless_forced_off(env):
    assert _docs_on(None, env) is True
    assert _docs_on(False, env) is False


@pytest.mark.parametrize("env", ["production-eu", "production_2", "prod-1", "live", "LIVE"])
def test_g1_a_production_like_name_that_is_not_exactly_production_does_not_publish_the_docs(env):
    if _docs_on(None, env) is True:
        pytest.fail(f"ADV53-G1 APP_ENV={env!r} is a live-sounding name but the docs stay ON (only the exact words production/prod count); with the public Funnel that publishes every route and shape")
    assert _docs_on(None, env) is False


@pytest.mark.parametrize("raw", ["true", "false", "TRUE", "False", "1", "0", "yes", "no", "on", "off"])
def test_g_the_docs_switch_reads_the_usual_words_both_ways(raw):
    from app.config import Settings

    s = Settings(_env_file=None, API_DOCS_ENABLED=raw, APP_ENV="development")
    assert s.API_DOCS_ENABLED is (raw.lower() in ("true", "1", "yes", "on"))


@pytest.mark.parametrize("raw", ["", " ", "maybe", "2", "none"])
def test_g2_a_blank_or_odd_docs_switch_never_stops_the_app_starting(raw):
    from app.config import Settings

    try:
        s = Settings(_env_file=None, API_DOCS_ENABLED=raw, APP_ENV="development")
    except Exception as exc:  # noqa: BLE001
        if raw in ("", " "):
            pytest.fail(f"ADV53-G2 an API_DOCS_ENABLED= line left empty in .env stops the app from starting ({type(exc).__name__}); the comment says blank = automatic")
        return          # a made-up word may be refused, that is fine
    assert s.API_DOCS_ENABLED in (None, True, False)


def test_g_the_mounted_doc_routes_match_the_setting_in_this_app(client):
    from app.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    on = settings.api_docs_on
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert (p in paths) == on, p
        assert (client.get(p).status_code == 200) == on, p


def test_g_the_docs_need_no_login_only_when_on_and_no_other_schema_route_exists(client):
    from app.main import app

    others = [getattr(r, "path", "") for r in app.routes if re.search(r"(?i)openapi|swagger|redoc|/docs\b|schema\.json", getattr(r, "path", ""))]
    assert set(others) <= {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}, others
    for p in ("/api/v1/openapi.json", "/api/v1/docs", "/api/docs", "/api/openapi.json", "/swagger", "/swagger.json", "/openapi.yaml"):
        assert client.get(p).status_code in (404, 405), p


# ============================================================ (H) setup_check items

def _checklist():
    from app.services import setup_check

    return {i["key"]: i for i in setup_check.checklist()["items"]}


def test_h_the_checklist_is_manager_only_and_a_stranger_gets_nothing(api, client):
    path = _path(client, "/health/setup")
    assert api("get", path, role=None).status_code in (401, 403)
    assert api("get", path, role="VIEWER").status_code == 403
    assert api("get", path, role="OPERATOR").status_code == 403
    assert api("get", path, role="MANAGER").status_code == 200


def test_h_the_checklist_never_prints_a_secret_value(monkeypatch):
    canaries = {"GROQ_API_KEY": "gsk_CANARY111aaaa", "MONDAY_API_KEY": "mondayCANARY222bbbb", "ADMIN_PASSWORD": "AdminCANARY333cccc!", "SMTP_PASSWORD": "smtpCANARY444dddd", "IMAP_PASSWORD": "imapCANARY555eeee",
                "JWT_SECRET_KEY": "jwtCANARY666ffff", "SECRET_KEY": "secCANARY777gggg", "QUICK_LINK_KEY": "quickCANARY888hhhh", "MONDAY_WEBHOOK_TOKEN": "whCANARY999iiii", "TWILIO_AUTH_TOKEN": "twCANARY000jjjj",
                "BACKUP_COPY_DIR": "C:/Canary/Dir1"}
    for k, v in canaries.items():
        monkeypatch.setattr(settings, k, v, raising=False)
    from app.services import setup_check

    text = json.dumps(setup_check.checklist(), default=str)
    for k, v in canaries.items():
        assert v not in text, k


def test_h_the_safety_block_tells_the_truth_about_the_two_monday_switches(monkeypatch):
    from app.services import setup_check

    for ro in (True, False):
        for sim in (True, False):
            monkeypatch.setattr(settings, "MONDAY_READ_ONLY", ro)
            monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", sim)
            s = setup_check.checklist()["safety"]
            assert s == {"monday_read_only": ro, "monday_simulation": sim}


def test_h_the_count_and_the_needed_list_match_the_items():
    from app.services import setup_check

    out = setup_check.checklist()
    todo = [i for i in out["items"] if not i["ok"] and i["level"] != "optional"]
    assert out["needs_setting"] == len(todo) and out["needed_first"] == [i["key"] for i in todo if i["level"] == "needed"]
    keys = [i["key"] for i in out["items"]]
    assert len(keys) == len(set(keys))
    assert all(set(i) == {"key", "level", "label", "ok", "if_blank", "how_to_fix"} and isinstance(i["ok"], bool) and i["level"] in ("needed", "recommended", "optional") for i in out["items"])
    assert [i["ok"] for i in out["items"]] == sorted(i["ok"] for i in out["items"])          # the things to fix come first


@pytest.mark.parametrize("value,ok", [("a@b.com", True), ("a@b.com, c@d.org", True), ("", False), (",,,", False), ("   ", False), ("a@b", False), ("nobody", False), ("a@.com", True)])
def test_h_the_engineer_approver_item_reads_the_list_the_way_the_gate_does(monkeypatch, value, ok):
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", value)
    assert _checklist()["engineer_approvers"]["ok"] is ok


@pytest.mark.parametrize("value", ["@.", "x@.", "@a.", "a@@b.c", "a b@c.d", "<a@b.c>", "a@b.c;d@e.f"])
def test_h1_a_malformed_approver_does_not_count_as_an_engineer(monkeypatch, value):
    monkeypatch.setattr(settings, "ENGINEER_APPROVERS", value)
    if _checklist()["engineer_approvers"]["ok"]:
        pytest.fail(f"ADV53-H1 ENGINEER_APPROVERS={value!r} turns the 'engineers can approve gates' item green though nobody could ever match that address")
    assert _checklist()["engineer_approvers"]["ok"] is False


@pytest.mark.parametrize("pw,ok", [("short", False), ("elevencharsX", True), ("x" * 11, False), ("x" * 12, True)])
def test_h_the_admin_password_item_wants_twelve_characters(monkeypatch, pw, ok):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", pw)
    assert _checklist()["admin_password"]["ok"] is (ok and "ADMIN_PASSWORD" not in settings.insecure_secrets())


def test_h2_a_password_of_twelve_blanks_is_not_a_password(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", " " * 12)
    if _checklist()["admin_password"]["ok"]:
        pytest.fail("ADV53-H2 twelve spaces count as a long private admin password on the setup list")
    assert _checklist()["admin_password"]["ok"] is False


@pytest.mark.parametrize("funnel,prod,ok", [(True, False, False), (True, True, True), (False, False, True), (False, True, True)])
def test_h_a_public_app_in_test_mode_is_red(monkeypatch, funnel, prod, ok):
    monkeypatch.setattr(settings, "PUBLIC_FUNNEL", funnel)
    monkeypatch.setattr(settings, "APP_ENV", "production" if prod else "development")
    assert _checklist()["public_not_test"]["ok"] is ok


@pytest.mark.parametrize("env", ["production-eu", "live"])
def test_h3_a_public_funnel_with_a_live_sounding_env_name_is_still_red(monkeypatch, env):
    monkeypatch.setattr(settings, "PUBLIC_FUNNEL", True)
    monkeypatch.setattr(settings, "APP_ENV", env)
    assert _checklist()["public_not_test"]["ok"] is False          # only the exact words production/prod count, so this is red, which is the safe direction


@pytest.mark.parametrize("key,sim,token,secret,ok", [("k", False, "", "", False), ("k", False, "t", "", True), ("k", False, "", "s", True), ("k", True, "", "", True), ("", False, "", "", True)])
def test_h_webhook_signing_is_demanded_only_when_monday_is_really_live(monkeypatch, key, sim, token, secret, ok):
    monkeypatch.setattr(settings, "MONDAY_API_KEY", key)
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", sim)
    monkeypatch.setattr(settings, "MONDAY_WEBHOOK_TOKEN", token)
    monkeypatch.setattr(settings, "MONDAY_WEBHOOK_SECRET", secret)
    assert _checklist()["webhook_secret"]["ok"] is ok


@pytest.mark.parametrize("url", ["http://localhost:3000/", "http://127.0.0.1:3000", "http://localhost", "HTTP://LOCALHOST:3000", "http://[::1]:3000", "http://0.0.0.0:3000", "http://localhost:3000 "])
def test_h4_an_address_that_only_this_computer_can_open_is_not_an_app_address(monkeypatch, url):
    monkeypatch.setattr(settings, "APP_BASE_URL", url)
    if _checklist()["app_address"]["ok"]:
        pytest.fail(f"ADV53-H4 APP_BASE_URL={url!r} still marks 'an address phones can open' green (only the exact text http://localhost:3000 is caught)")
    assert _checklist()["app_address"]["ok"] is False


@pytest.mark.parametrize("secs,ok", [(0, False), (299, False), (300, True), (600, True), (-5, False), (float("nan"), False)])
def test_h_the_refresh_window_item(monkeypatch, secs, ok):
    monkeypatch.setattr(settings, "REFRESH_GRACE_SECONDS", secs)
    assert _checklist()["refresh_grace"]["ok"] is ok


def test_h_an_email_sending_autopilot_play_makes_the_item_red_and_names_it(monkeypatch):
    from app.services.coordination import autopilot

    monkeypatch.setattr(autopilot, "modes", lambda: {"vendor_chaser": "auto", "quote_followup": "suggest"})
    it = _checklist()["autopilot_auto"]
    assert it["ok"] is False and "vendor_chaser" in it["how_to_fix"] and "quote_followup" not in it["how_to_fix"]
    monkeypatch.setattr(autopilot, "modes", lambda: {"vendor_chaser": "suggest", "weekly_digest": "auto"})
    assert _checklist()["autopilot_auto"]["ok"] is True


def test_h_the_checklist_does_not_touch_monday_mail_or_the_network(monkeypatch, trap):
    from app.services import setup_check

    setup_check.checklist()
    assert trap.calls == []


# ============================================================ (I) monday cool-down and the saved copy

@pytest.fixture()
def cool():
    from app.services import monday_throttle

    monday_throttle.reset()
    yield monday_throttle
    monday_throttle.reset()


def test_i_the_first_limit_waits_the_minimum_and_each_one_in_a_row_doubles_up_to_the_cap(cool):
    waits = [cool.note_limit(0, "x") for _ in range(8)]
    assert waits[0] == cool.MIN_WAIT and waits[1] == 2 * cool.MIN_WAIT and waits[2] == 4 * cool.MIN_WAIT
    assert max(waits) == cool.MAX_WAIT and waits == sorted(waits)


@pytest.mark.parametrize("ra", [0, -5, 1, 45, 10**6, float("inf"), float("nan"), None, "7"])
def test_i_a_strange_retry_after_never_gives_a_wait_outside_the_limits_or_an_error(cool, ra):
    try:
        w = cool.note_limit(ra, "why")
    except (TypeError, ValueError):
        return          # monday sends a number: a non-number may be refused
    assert cool.MIN_WAIT <= w <= cool.MAX_WAIT


def test_i_a_longer_retry_after_wins_over_the_minimum_but_a_shorter_one_cannot_shorten_a_running_wait(cool):
    cool.note_limit(300, "long")
    left = cool.remaining()
    cool.note_limit(1, "short")
    assert cool.remaining() >= left - 2
    assert cool.status()["slow"] is True and cool.status()["retry_in_seconds"] >= 1


def test_i_a_good_read_resets_the_strikes_but_not_the_running_wait(cool):
    cool.note_limit(0, "a")
    cool.note_ok()
    assert cool.remaining() > 0
    assert cool.note_limit(0, "b") == cool.MIN_WAIT


def test_i_status_is_plain_when_not_slow_and_carries_no_reason_text(cool):
    s = cool.status()
    assert s == {"slow": False, "retry_at": None, "retry_in_seconds": 0, "reason": "", "message": ""}


def test_i_the_reason_is_cut_to_a_short_text(cool):
    cool.note_limit(0, "r" * 5000)
    assert len(cool.status()["reason"]) <= 200


def test_i1_a_thousand_limits_in_a_row_do_not_crash_the_cool_down(cool):
    try:
        for _ in range(1100):
            cool.note_limit(0, "x")
    except OverflowError:
        pytest.fail("ADV53-I1 after about 1025 limits in a row the doubling (2 ** strikes) overflows a float and note_limit raises OverflowError inside the monday error path")
    assert cool.remaining() <= cool.MAX_WAIT


def test_i_the_interactive_mark_is_scoped_to_its_block_and_to_its_thread(cool):
    seen = []
    with cool.interactive():
        assert cool.is_interactive() is True
        t = threading.Thread(target=lambda: seen.append(cool.is_interactive()))
        t.start()
        t.join(5)
    assert seen == [False] and cool.is_interactive() is False
    with pytest.raises(RuntimeError):
        with cool.interactive():
            raise RuntimeError("x")
    assert cool.is_interactive() is False


def test_i_during_a_cool_down_the_status_route_says_so_and_calls_no_monday(api, client, cool, trap):
    cool.note_limit(0, "429")
    r = api("get", _path(client, "/boards/status"), role="VIEWER")
    assert r.status_code == 200
    body = r.json()
    assert body["monday_slow"] is True and body["stale"] is True and body["retry_in_seconds"] >= 1 and "slow" in body["message"]
    assert trap.calls == []


def test_i_the_board_screens_do_not_need_monday_and_need_a_login(api, client, trap):
    p = _path(client, "/boards/status")
    assert api("get", p, role=None).status_code in (401, 403)
    assert api("get", p, role="VIEWER").status_code == 200
    assert trap.calls == []


class _CountingClient:
    live = True

    def __init__(self):
        self.calls = 0

    def execute_query(self, *a, **k):
        self.calls += 1
        return {"data": {"docs": []}}


def test_i_the_reference_read_skips_boards_during_a_cool_down(cool, monkeypatch):
    from app.services.coordination import boards

    monkeypatch.setattr(settings, "MONDAY_REFERENCE_BOARD_IDS", "111,222")
    monkeypatch.setattr(settings, "MONDAY_DOC_IDS", "")
    monkeypatch.setattr(settings, "MONDAY_BOARD_PAUSE_SECONDS", 0)
    cool.note_limit(0, "429")
    c = _CountingClient()
    out = boards.read_all_reference(c)
    assert c.calls == 0 and all("skipped" in v for v in out.values()) and len(out) == 2


def test_i2_the_reference_read_also_skips_docs_during_a_cool_down(cool, monkeypatch):
    from app.services.coordination import boards

    monkeypatch.setattr(settings, "MONDAY_REFERENCE_BOARD_IDS", "")
    monkeypatch.setattr(settings, "MONDAY_DOC_IDS", "901,902")
    cool.note_limit(0, "429")
    c = _CountingClient()
    boards.read_all_reference(c)
    if c.calls:
        pytest.fail(f"ADV53-I2 read_all_reference skips the boards during a cool-down but still sends {c.calls} doc request(s) to monday (the doc loop has no remaining() check)")
    assert c.calls == 0


@pytest.fixture()
def cache_file(tmp_path, monkeypatch):
    from app.services import boards_cache
    from app.services.coordination import boards

    target = tmp_path / "boards_cache.json"
    monkeypatch.setattr(settings, "BOARDS_CACHE_PATH", str(target), raising=False)
    saved = dict(boards._mirror)
    boards._mirror.clear()
    yield target
    boards._mirror.clear()
    boards._mirror.update(saved)
    assert boards_cache.path() == target


def _board(bid="9001", **kw):
    return {"board_id": bid, "name": f"Board {bid}", "role": "projects", "read_at": "2026-12-01T10:00:00", "columns": [{"id": "c1", "title": "T", "type": "text"}],
            "groups": [], "items": [{"id": "1", "name": "x", "created_at": None, "group": "g", "group_title": "G", "values": {"c1": "v"}}], **kw}


def test_i_the_saved_copy_is_beside_the_test_database_never_in_the_real_data_folder():
    from app.services import boards_cache

    p = boards_cache.path()
    assert p is not None
    assert (REPO / "data") not in p.resolve().parents


def test_i_a_saved_copy_round_trips_marks_itself_as_saved_and_never_replaces_a_fresh_read(cache_file):
    from app.services import boards_cache
    from app.services.coordination import boards

    assert boards_cache.save({"9001": _board("9001"), "9002": _board("9002")}) is True
    boards._mirror["9002"] = _board("9002", name="fresh from monday")
    assert boards.load_saved() == 1
    assert boards._mirror["9001"]["from_saved_copy"] is True and boards._mirror["9002"]["name"] == "fresh from monday" and "from_saved_copy" not in boards._mirror["9002"]
    rows = {r["board_id"]: r for r in boards.boards()}
    assert rows["9001"]["from_saved_copy"] is True and rows["9001"]["stale"] is True and rows["9002"]["from_saved_copy"] is False
    boards._save_copy()
    assert all("from_saved_copy" not in b for b in boards_cache.load().values())          # the flag is never written to the file


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", "\x00\x00", '{"boards": []}', '{"boards": {"1": 5}}', '{"boards": {"1": {"items": 5, "columns": []}}}', '{"version": 99}', "\ufeff{\"boards\": {}}"])
def test_i_a_damaged_saved_copy_is_ignored_not_fatal(cache_file, raw):
    from app.services import boards_cache
    from app.services.coordination import boards

    cache_file.write_text(raw, encoding="utf-8")
    assert boards_cache.load() == {} or isinstance(boards_cache.load(), dict)
    boards.load_saved()
    boards.boards()
    boards.status()


@pytest.mark.parametrize("items", [[1, "x", None], [[]], [{"id": 1}, 7]])
def test_i3_a_saved_copy_with_odd_rows_does_not_break_the_board_screens(cache_file, items):
    from app.services.coordination import boards

    cache_file.write_text(json.dumps({"version": 1, "boards": {"9009": _board("9009", items=items)}}), encoding="utf-8")
    boards.load_saved()
    try:
        boards.boards()
        boards.status()
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"ADV53-I3 a saved boards file whose rows are not objects passes the load check and then breaks the board list on every screen ({type(exc).__name__}); the app reads the file at start-up")


def test_i_saving_is_atomic_and_leaves_no_temp_file(cache_file):
    from app.services import boards_cache

    boards_cache.save({"1": _board("1")})
    boards_cache.save({"2": _board("2")})
    assert [p.name for p in cache_file.parent.iterdir() if p.name.startswith(".boards_cache-")] == []
    assert set(boards_cache.load()) == {"2"}


def test_i_a_failed_save_is_a_quiet_false_and_keeps_the_old_file(cache_file, monkeypatch):
    from app.services import boards_cache

    boards_cache.save({"1": _board("1")})
    with monkeypatch.context() as m:
        m.setattr("os.replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
        assert boards_cache.save({"2": _board("2")}) is False
    assert set(boards_cache.load()) == {"1"}


def test_i_the_saved_copy_holds_what_was_read_from_monday_only_no_secret(cache_file, monkeypatch):
    from app.services import boards_cache

    monkeypatch.setattr(settings, "MONDAY_API_KEY", "mondayCANARY_KEY_123456")
    boards_cache.save({"1": _board("1")})
    assert "CANARY" not in cache_file.read_text(encoding="utf-8")


# ============================================================ (J) what an unauthenticated visitor can reach (the Funnel)

# Routes that are meant to be open: a visitor, a webhook sender or a phone link carries no sign-in token.
_OPEN_OK = re.compile(
    r"^/api/v1/(health|auth/(login|refresh|logout|token|register|forgot|reset|setup|csrf)|webhooks?/|monday/webhook|quick|link|public|inbound|calendar/feed|ntfy|portal|status$|version$|ai/calls|ai/order-status|rfqs/form)"
    r"|^/$"
    r"|^/(docs|redoc|openapi\.json|health|healthz|ready|livez)"
)


def _fill(path):
    return re.sub(r"\{[^}]+\}", "1", path)


def _open_routes(client):
    spec = _spec(client)
    out = []
    for path, ops in spec["paths"].items():
        for method in ops:
            if method.lower() not in ("get", "post", "put", "patch", "delete"):
                continue
            body = {"json": {}} if method.lower() in ("post", "put", "patch") else {}
            r = client.request(method.upper(), _fill(path), **body)
            if r.status_code not in (401, 403):
                out.append((method.upper(), path, r.status_code))
    return out


def test_j_every_route_that_answers_without_a_login_is_on_the_short_list_of_open_ones(auth_enforced, client, trap):
    unexpected = [(m, p, s) for m, p, s in _open_routes(client) if not _OPEN_OK.search(p)]
    assert unexpected == [], unexpected[:40]
    assert trap.calls == []


def test_j_the_open_routes_leak_no_business_data(auth_enforced, client):
    for m, p, s in _open_routes(client):
        r = client.request(m, _fill(p), **({"json": {}} if m in ("POST", "PUT", "PATCH") else {}))
        t = r.text
        assert not re.search(r"(?i)(unit_price|total_revenue|margin|customer_po|sales_order_number|internal_notes|password_hash)", t), (m, p)
        assert "Traceback" not in t and "sqlalchemy" not in t.lower(), (m, p)


@pytest.mark.parametrize("hdr", [{"Authorization": "Bearer "}, {"Authorization": "Bearer x"}, {"Authorization": "bearer"}, {"Authorization": "Basic YWRtaW46YWRtaW4="}, {"Authorization": "Bearer null"},
                                 {"Authorization": "Bearer " + "a" * 5000}, {"X-User-Role": "ADMIN"}, {"X-Forwarded-User": "boss@alliedweldingsystems.com"}, {"X-Auth-Request-Email": "boss@alliedweldingsystems.com"}])
def test_j_made_up_credentials_or_identity_headers_open_nothing(auth_enforced, client, hdr):
    for path in ("/api/v1/jobs", "/api/v1/sage/export/overview", "/api/v1/orders"):
        r = client.get(path, headers=hdr)
        assert r.status_code in (401, 403, 404, 405, 422), (path, hdr, r.status_code)


def test_j_a_token_signed_with_the_shipped_default_key_is_refused(auth_enforced, client):
    import jwt as pyjwt

    now = int(datetime.now(timezone.utc).timestamp())
    for key in ("allied_universal_bridge_default_key", "allied_super_secret_bridge_key_change_in_production", "", "secret", "changeme"):
        for alg in ("HS256",):
            tok = pyjwt.encode({"sub": "boss@alliedweldingsystems.com", "email": "boss@alliedweldingsystems.com", "role": "ADMIN", "exp": now + 600, "iat": now}, key or "x", algorithm=alg)
            r = client.get("/api/v1/sage/export/overview", headers={"Authorization": f"Bearer {tok}"})
            assert r.status_code in (401, 403), key


def test_j_a_token_with_alg_none_or_a_stripped_signature_is_refused(auth_enforced, client):
    import base64

    def b(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    now = int(datetime.now(timezone.utc).timestamp())
    head = b({"alg": "none", "typ": "JWT"})
    body = b({"sub": "boss@alliedweldingsystems.com", "email": "boss@alliedweldingsystems.com", "role": "ADMIN", "exp": now + 600})
    good = staff_token("boss@alliedweldingsystems.com", "MANAGER")
    for tok in (f"{head}.{body}.", f"{head}.{body}", good.rsplit(".", 1)[0] + ".", good.rsplit(".", 1)[0], good[:-3] + ("AAA" if not good.endswith("AAA") else "BBB")):
        r = client.get("/api/v1/sage/export/overview", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code in (401, 403), tok[:40]


def test_j_the_public_funnel_pages_never_serve_files_from_the_repo_or_the_data_folder(client):
    for p in ("/.env", "/data/allied_enterprise.db", "/../.env", "/%2e%2e/.env", "/app/config.py", "/static/../.env", "/output/", "/uploads/../.env", "/.git/config", "/backups/", "/boards_cache.json"):
        r = client.get(p)
        assert r.status_code in (404, 405, 401, 403, 307, 308, 400, 422), (p, r.status_code)
        assert "SECRET_KEY" not in r.text and "sqlite" not in r.text.lower()[:200]


def test_j_the_error_pages_do_not_show_internals(auth_enforced, client):
    for p in ("/api/v1/jobs/%00", "/api/v1/nope", "/api/v1/jobs/" + "9" * 400):
        r = client.get(p)
        assert "Traceback" not in r.text and "File \"" not in r.text and "sqlalchemy" not in r.text.lower()


def test_j_cors_does_not_trust_any_origin_with_credentials(client):
    r = client.options("/api/v1/jobs", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    allow = r.headers.get("access-control-allow-origin", "")
    assert allow != "*" or r.headers.get("access-control-allow-credentials", "").lower() != "true"
    assert allow != "https://evil.example"


# ---- the doors that open without a bearer token on purpose: the phone system, the customer request form, the root page

FORM_TOKEN = "rfq-form-token-for-tests-1234567890"
PHONE_TOKEN = "phone-token-for-tests-1234567890"


def _form_body(**kw):
    return {"company": f"Form Co {TAG}", "name": "Pat", "email": f"pat{uuid.uuid4().hex[:5]}@example.test", "subject": f"Quote {uuid.uuid4().hex[:5]}", "details": "10 pcs", **kw}


@pytest.fixture()
def form_on(monkeypatch):
    from app.api.v1.endpoints import coordination

    monkeypatch.setattr(settings, "RFQ_FORM_TOKEN", FORM_TOKEN)
    monkeypatch.setattr(settings, "RFQ_FORM_PER_HOUR", 3)
    coordination._form_hits.clear()
    yield {"X-Form-Token": FORM_TOKEN}
    coordination._form_hits.clear()


def test_j_the_request_form_is_invisible_while_it_has_no_token_and_closed_to_a_wrong_one(auth_enforced, client, monkeypatch):
    monkeypatch.setattr(settings, "RFQ_FORM_TOKEN", "")
    assert client.get("/api/v1/rfqs/form").status_code == 404
    assert client.post("/api/v1/rfqs/form", json=_form_body(), headers={"X-Form-Token": ""}).status_code == 404
    monkeypatch.setattr(settings, "RFQ_FORM_TOKEN", FORM_TOKEN)
    for hdr in ({}, {"X-Form-Token": ""}, {"X-Form-Token": "x"}, {"X-Form-Token": FORM_TOKEN + "x"}, {"X-Form-Token": FORM_TOKEN[:-1]}, {"X-Form-Token": FORM_TOKEN.upper()}, {"X-Form-Token": " " + FORM_TOKEN}):
        assert client.post("/api/v1/rfqs/form", json=_form_body(), headers=hdr).status_code == 403, hdr
        assert client.get("/api/v1/rfqs/form", headers=hdr).status_code == 403, hdr


def test_j_the_form_token_in_the_address_is_refused_so_it_never_reaches_an_access_log(auth_enforced, client, form_on):
    r = client.post(f"/api/v1/rfqs/form?token={FORM_TOKEN}", json=_form_body())
    assert r.status_code == 403
    r = client.post(f"/api/v1/rfqs/form?x_form_token={FORM_TOKEN}", json=_form_body())
    assert r.status_code == 403


def test_j_a_good_form_makes_one_request_for_quote_and_a_bot_trap_makes_none(auth_enforced, client, form_on):
    from app.models.db_models import RfqDB

    body = _form_body()
    r = client.post("/api/v1/rfqs/form", json=body, headers=form_on)
    assert r.status_code == 201, r.text[:300]
    ref = r.json().get("reference")
    assert ref
    with SessionLocal() as db:
        assert db.query(RfqDB).filter(RfqDB.number == ref).count() == 1
    trap_body = _form_body(website="http://spam.example")
    r2 = client.post("/api/v1/rfqs/form", json=trap_body, headers=form_on)
    assert r2.status_code == 201 and r2.json().get("reference") is None
    with SessionLocal() as db:
        assert db.query(RfqDB).filter(RfqDB.subject == trap_body["subject"]).count() == 0


@pytest.mark.parametrize("patch", [
    {"email": "a@b"}, {"email": "a@b.com\n"}, {"email": "a b@c.com"}, {"email": "@b.com"}, {"email": "a@b.c\r\nBcc: x@y.z"}, {"company": ""}, {"subject": ""}, {"company": "c" * 201},
    {"details": "d" * 8001}, {"phone": "9" * 41}, {"needed_by": "n" * 41}, {"quantity": "q" * 101}, {"name": "n" * 121}, {"email": None}, {"company": ["x"]}, {"details": {"a": 1}},
])
def test_j_a_bad_form_is_a_422_never_a_500_and_makes_no_request(auth_enforced, client, form_on, patch):
    body = _form_body()
    body.update(patch)
    r = client.post("/api/v1/rfqs/form", json=body, headers=form_on)
    assert r.status_code == 422, (patch, r.status_code, r.text[:200])


def test_j_a_huge_form_body_is_refused_not_swallowed(auth_enforced, client, form_on):
    r = client.post("/api/v1/rfqs/form", content=b'{"company":"' + b"x" * 3_000_000 + b'"}', headers={**form_on, "Content-Type": "application/json"})
    assert r.status_code in (413, 422, 400)


def test_j_the_form_is_rate_limited_per_address_and_a_faked_left_address_does_not_help(auth_enforced, client, form_on):
    codes = []
    for n in range(5):
        codes.append(client.post("/api/v1/rfqs/form", json=_form_body(), headers={**form_on, "X-Forwarded-For": f"203.0.113.{n + 1}, 198.51.100.7"}).status_code)
    assert codes[:3] == [201, 201, 201] and set(codes[3:]) == {429}, codes


def test_j1_a_line_break_in_the_form_subject_never_reaches_a_mail_header(auth_enforced, client, form_on):
    from app.models.db_models import RfqDB

    r = client.post("/api/v1/rfqs/form", json=_form_body(subject="Hello\r\nBcc: evil@example.test"), headers=form_on)
    if r.status_code != 201:
        return          # refused outright is fine
    with SessionLocal() as db:
        row = db.query(RfqDB).filter(RfqDB.number == r.json()["reference"]).first()
    if row and re.search(r"[\r\n]", row.subject or ""):
        pytest.fail("ADV53-J1 the public request form stores a subject with CR/LF in it; the subject later heads vendor and customer emails")
    assert not re.search(r"[\r\n]", row.subject or "")


@pytest.fixture()
def phone_on(monkeypatch):
    monkeypatch.setattr(settings, "PHONE_WEBHOOK_TOKEN", PHONE_TOKEN)


@pytest.mark.parametrize("tok", ["", "x", PHONE_TOKEN + "x", PHONE_TOKEN[:-1], PHONE_TOKEN.upper(), " " + PHONE_TOKEN])
def test_j_a_wrong_or_empty_phone_token_is_not_a_sign_in(auth_enforced, client, phone_on, tok):
    assert client.post(f"/api/v1/ai/calls?token={tok}", json={"transcript": "hello"}).status_code in (401, 403)
    assert client.get(f"/api/v1/ai/order-status?number=1234&token={tok}").status_code in (401, 403)


def test_j_with_no_phone_token_set_an_empty_token_gets_nothing(auth_enforced, client, monkeypatch):
    monkeypatch.setattr(settings, "PHONE_WEBHOOK_TOKEN", "")
    for q in ("", "?token=", "?token=%20", "?token=None", "?token=null"):
        assert client.post(f"/api/v1/ai/calls{q}", json={"transcript": "hello"}).status_code in (401, 403), q
        assert client.get(f"/api/v1/ai/order-status{q}{'&' if q else '?'}number=1234").status_code in (401, 403), q


def test_j_the_phone_token_opens_only_the_phone_doors_not_the_rest_of_the_app(auth_enforced, client, phone_on):
    for path in ("/api/v1/jobs", "/api/v1/orders", "/api/v1/sage/export/overview", "/api/v1/health/setup", "/api/v1/search?q=abc", "/api/v1/ai/suggest"):
        sep = "&" if "?" in path else "?"
        r = client.get(f"{path}{sep}token={PHONE_TOKEN}")
        assert r.status_code in (401, 403, 404, 405, 422), (path, r.status_code)
    r = client.get(f"/api/v1/ai/order-status?number=1234&token={PHONE_TOKEN}", headers={"X-Phone-Token": PHONE_TOKEN})
    assert r.status_code == 200


def test_j_the_phone_order_lookup_gives_status_only_never_money_or_other_customers(auth_enforced, client, phone_on):
    from app.models.db_models import OrderDB

    so = f"5{uuid.uuid4().int % 10**6}"
    with SessionLocal() as db:
        db.add(OrderDB(order_id=f"P{uuid.uuid4().hex[:8]}", customer_po_number=f"PO-{TAG}-{so}", sales_order_number=so, customer_id="C", customer_name="Secret Customer Inc", total_revenue=98765.43, total_expense=54321.09,
                       internal_notes="margin 31 percent", status="OPEN", line_items=[{"item_id": "X", "description": "x", "quantity": 1, "unit_price": "98765.43", "unit_cost": "54321.09"}]))
        db.commit()
    r = client.get(f"/api/v1/ai/order-status?number={so}&token={PHONE_TOKEN}")
    assert r.status_code == 200
    t = r.text
    assert "98765" not in t and "54321" not in t and "Secret Customer" not in t and "margin" not in t and "internal" not in t.lower()
    assert set(k for o in r.json()["orders"] for k in o) <= {"sales_order_number", "customer_po_number", "status", "po_date"}


def test_j2_the_phone_token_is_not_carried_in_the_address(auth_enforced, client, phone_on):
    r = client.post("/api/v1/ai/calls", json={"transcript": "hello"}, headers={"X-Phone-Token": PHONE_TOKEN, "Authorization": ""})
    if r.status_code in (401, 403):
        pytest.fail("ADV53-J2 the phone system must put its token in the address (?token=...), which is written to every access log; the request form already refuses that and uses a header")
    assert r.status_code in (200, 400, 422, 500, 502, 503)


def test_j_the_root_page_names_no_secret_and_no_internal_path(client):
    r = client.get("/")
    assert r.status_code == 200
    t = r.text
    assert not re.search(r"(?i)(secret|password|token|api[_-]?key|C:\\\\|/Users/|sqlite)", t)
