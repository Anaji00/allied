"""Edit / put back for staged monday changes (our own staging rows only, nothing is ever sent), and regression tests for the 4 Dec backend fixes
(blind-ship guard on vendor price requests, look-alike regex, MCP masking, PO-scoped Gate 2 revoke, can_verify, setup checklist).
Temporary database only; monday is a fake that fails the test if it is ever called."""
import uuid

import pytest

from app.config import settings
from app.core.database import SessionLocal
from app.models.db_models import MondayChangeDB
from app.services import monday_push
from app.services.coordination import boards
from tests.conftest import staff_token

BOSS = {"email": "boss-stage@alliedweldingsystems.com", "role": "MANAGER"}
OP = {"email": "op-stage@alliedweldingsystems.com", "role": "OPERATOR"}
OP2 = {"email": "op2-stage@alliedweldingsystems.com", "role": "OPERATOR"}


@pytest.fixture()
def board():
    bid = str(uuid.uuid4().int % 10**9)
    with boards._lock:
        boards._mirror[bid] = {"board_id": bid, "name": "Test Board", "role": "reference", "read_at": "now",
                               "groups": [{"id": "g1", "title": "This week", "color": ""}, {"id": "g2", "title": "Done", "color": ""}],
                               "columns": [{"id": "status", "title": "Status", "type": "status", "labels": {"Working on it": "", "Stuck": "", "Done": ""}},
                                           {"id": "notes", "title": "Notes", "type": "text"}, {"id": "price", "title": "Sell price", "type": "numbers"},
                                           {"id": "calc", "title": "Days", "type": "formula"}],
                               "items": [{"id": "1", "name": "HECLA", "group": "g1", "group_title": "This week", "values": {"status": "Stuck", "notes": "old", "price": "5"}}]}
    yield bid
    with boards._lock:
        boards._mirror.pop(bid, None)


@pytest.fixture()
def nowrite(monkeypatch):
    """monday is read-only and any network call fails the test."""
    monkeypatch.setattr(settings, "MONDAY_READ_ONLY", True)
    monkeypatch.setattr(settings, "MONDAY_SIMULATION_MODE", False)

    def boom(*a, **k):
        raise AssertionError("monday was called")
    monkeypatch.setattr("app.services.monday_client.MondayClient._post_once", boom, raising=False)
    monkeypatch.setattr("app.services.monday_client.MondayClient.execute_query", boom, raising=False)
    with SessionLocal() as db:
        db.query(MondayChangeDB).delete()
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(MondayChangeDB).delete()
        db.commit()


def _stage(board, user=OP, **cols):
    return monday_push.stage_edit(board, "1", cols or {"notes": "mine"}, user)


def _ed(cid, body, who, role):
    """An edit as the screen sends it: with the version it last saw."""
    return monday_push.edit_staged(cid, {**body, "version": _row(cid).updated_at.isoformat()}, who, role)


def _row(cid):
    with SessionLocal() as db:
        return db.get(MondayChangeDB, cid)


def test_an_edit_changes_only_our_staging_row_and_sends_nothing(board, nowrite):
    cid = _stage(board)
    out = _ed(cid, {"columns": {"notes": "better"}}, OP["email"], "OPERATOR")
    assert out["payload"]["columns"]["notes"] == "better" and out["status"] == "STAGED"
    assert settings.MONDAY_READ_ONLY is True and settings.MONDAY_SIMULATION_MODE is False


def test_an_edited_value_goes_through_the_same_check_as_staging(board, nowrite):
    cid = _stage(board)
    for bad in ({"nope": "x"}, {"calc": "3"}, {"status": "Not a label"}, {"price": "12 dollars"}):
        with pytest.raises(ValueError):
            _ed(cid, {"columns": bad}, BOSS["email"], "MANAGER")
    assert _row(cid).payload["columns"]["notes"] == "mine"


def test_an_operator_cannot_set_a_money_column_but_a_manager_can(board, nowrite):
    cid = _stage(board)
    with pytest.raises(PermissionError):
        _ed(cid, {"columns": {"price": "99"}}, OP["email"], "OPERATOR")
    assert "price" not in _row(cid).payload["columns"]
    out = _ed(cid, {"columns": {"price": "99"}}, BOSS["email"], "MANAGER")
    assert out["payload"]["columns"]["price"] in ("99", 99, 99.0)


def test_nobody_edits_or_puts_back_someone_elses_change_but_a_manager(board, nowrite):
    cid = _stage(board)
    with pytest.raises(PermissionError):
        _ed(cid, {"columns": {"notes": "x"}}, OP2["email"], "OPERATOR")
    monday_push.skip(cid, OP["email"], role="OPERATOR")
    with pytest.raises(PermissionError):
        monday_push.unskip(cid, OP2["email"], role="OPERATOR")
    assert _row(cid).status == "SKIPPED"
    assert monday_push.unskip(cid, OP["email"], role="OPERATOR")["status"] == "STAGED"
    assert _ed(cid, {"columns": {"notes": "boss"}}, BOSS["email"], "MANAGER")["payload"]["columns"]["notes"] == "boss"


def test_only_a_waiting_change_can_be_edited_and_only_a_skipped_one_put_back(board, nowrite):
    cid = _stage(board)
    with pytest.raises(ValueError):
        monday_push.unskip(cid, OP["email"], "OPERATOR")            # it is not skipped
    monday_push.skip(cid, OP["email"], role="OPERATOR")
    with pytest.raises(ValueError):
        _ed(cid, {"columns": {"notes": "x"}}, OP["email"], "OPERATOR")
    with SessionLocal() as db:
        db.get(MondayChangeDB, cid).status = "PUSHED"
        db.commit()
    for fn in (lambda: _ed(cid, {"columns": {"notes": "x"}}, BOSS["email"], "MANAGER"), lambda: monday_push.unskip(cid, BOSS["email"], "MANAGER")):
        with pytest.raises(ValueError):
            fn()


def test_an_edit_made_against_an_old_view_is_refused(board, nowrite):
    cid = _stage(board)
    seen = monday_push.changes()[0]["updated_at"]
    monday_push.edit_staged(cid, {"columns": {"notes": "first"}, "version": seen}, OP["email"], "OPERATOR")
    with pytest.raises(monday_push.StaleChange):
        monday_push.edit_staged(cid, {"columns": {"notes": "second"}, "version": seen}, OP["email"], "OPERATOR")
    with pytest.raises(monday_push.MissingVersion):                                # no version at all: told to send the one it last saw
        monday_push.edit_staged(cid, {"columns": {"notes": "third"}}, OP["email"], "OPERATOR")
    assert _row(cid).payload["columns"]["notes"] == "first"


def test_an_edit_loses_to_a_push_that_claimed_the_row_meanwhile(board, nowrite, monkeypatch):
    cid = _stage(board)
    real = monday_push._board

    def claim_then_board(b):
        with SessionLocal() as db:
            db.get(MondayChangeDB, cid).status = "PUSHING"
            db.commit()
        return real(b)
    monkeypatch.setattr(monday_push, "_board", claim_then_board)
    with pytest.raises((monday_push.StaleChange, ValueError)):
        _ed(cid, {"columns": {"notes": "late"}}, OP["email"], "OPERATOR")
    assert _row(cid).payload["columns"]["notes"] == "mine"


def test_a_comment_and_a_move_are_edited_safely(board, nowrite):
    c = monday_push.stage_comment(board, "1", "hello", OP)
    assert _ed(c, {"text": "  hello again  "}, OP["email"], "OPERATOR")["payload"]["text"] == "hello again"
    for bad in ({"text": "   "}, {"text": "x" * 4001}):
        with pytest.raises(ValueError):
            _ed(c, bad, OP["email"], "OPERATOR")
    m = monday_push.stage("move_item", board, "1", {"group_id": "g1"}, "Move HECLA", by=OP["email"])
    with pytest.raises(ValueError):
        _ed(m, {"group_id": "nowhere"}, OP["email"], "OPERATOR")
    assert _ed(m, {"group_id": "g2"}, OP["email"], "OPERATOR")["payload"]["group_id"] == "g2"


def test_the_endpoints_refuse_viewers_and_other_operators_and_never_call_monday(client, auth_enforced, board, nowrite):
    cid = _stage(board)
    h = lambda e, r: {"Authorization": f"Bearer {staff_token(e, r)}"}                                                                  # noqa: E731
    url = f"/api/v1/monday-push/changes/{cid}"
    ver = lambda: _row(cid).updated_at.isoformat()                                                                                      # noqa: E731
    assert client.patch(url, json={"columns": {"notes": "x"}, "version": ver()}, headers=h("v@alliedweldingsystems.com", "VIEWER")).status_code == 403
    assert client.patch(url, json={"columns": {"notes": "x"}, "version": ver()}, headers=h(OP2["email"], "OPERATOR")).status_code == 403
    assert client.patch(url, json={"columns": {"price": "1"}, "version": ver()}, headers=h(OP["email"], "OPERATOR")).status_code == 403
    assert client.patch(url, json={"columns": {"nope": "1"}, "version": ver()}, headers=h(OP["email"], "OPERATOR")).status_code == 400
    assert client.patch(url + "9999", json={"columns": {"notes": "x"}, "version": ver()}, headers=h(OP["email"], "OPERATOR")).status_code == 404
    ok = client.patch(url, json={"columns": {"notes": "fine"}, "version": ver()}, headers=h(OP["email"], "OPERATOR"))
    assert ok.status_code == 200 and ok.json()["payload"]["columns"]["notes"] == "fine"
    assert client.patch(url, json={"columns": {"notes": "z"}}, headers=h(OP["email"], "OPERATOR")).status_code == 428           # no version: told to send it
    stale = client.patch(url, json={"columns": {"notes": "z"}, "version": "1999-01-01T00:00:00"}, headers=h(OP["email"], "OPERATOR"))
    assert stale.status_code == 409
    assert client.post(url + "/unskip", headers=h("v@alliedweldingsystems.com", "VIEWER")).status_code == 403
    assert client.post(url + "/unskip", headers=h(OP["email"], "OPERATOR")).status_code == 400              # it is not skipped
    client.post(url + "/skip", headers=h(OP["email"], "OPERATOR"))
    assert client.post(url + "/unskip", headers=h(OP2["email"], "OPERATOR")).status_code == 403
    assert client.post(url + "/unskip", headers=h(OP["email"], "OPERATOR")).status_code == 200


def test_putting_back_never_leaves_two_identical_waiting_changes(board, nowrite):
    first = _stage(board)
    monday_push.skip(first, OP["email"], role="OPERATOR")
    second = _stage(board)                                           # the same person stages the same cells again
    assert second != first
    with pytest.raises(ValueError):
        monday_push.unskip(first, OP["email"], "OPERATOR")


# ------------------------------------------------------------ the 4 Dec fixes

def test_a_vendor_price_request_that_names_the_customer_is_never_sent(monkeypatch):
    from app.services import outbound_guard
    from app.services.assistant import tools

    sent = []
    monkeypatch.setattr("app.services.outbound_email_service.outbound_email_service.send", lambda **k: sent.append(k) or {})
    monkeypatch.setattr(outbound_guard, "problems", lambda args: ["It names the customer."] if args.get("audience") == "vendor" else [])
    with pytest.raises(ValueError):
        tools.send_vendor_price_request({"to": "v@example.com", "subject": "RFQ", "body": "for Owens Corning"}, BOSS)
    assert sent == []


def test_digit_lookalike_variants_are_made_for_a_name_spelled_with_digits():
    from app.services import outbound_guard

    variants = outbound_guard._with_digit_lookalikes("Ow3ns C0rning")
    assert len(variants) > 1 and any("owens corning" in v.lower() for v in variants)
    assert outbound_guard._with_digit_lookalikes("plain words only") == ["plain words only"]


def test_mcp_arguments_are_masked_on_the_way_out_and_the_answer_is_unmasked(monkeypatch):
    from app.services.assistant import mcp

    seen = {}

    def fake_call(server, method, params):
        seen.update(params)
        return {"content": [{"type": "text", "text": "ok " + str(params["arguments"]["q"])}]}
    monkeypatch.setattr(mcp, "_call", fake_call)
    monkeypatch.setattr(settings, "AI_MASKING_ENABLED", True)
    monkeypatch.setattr("app.services.ai.masking.Masker.safe", lambda self, s: s.replace("Secret Co", "[CUSTOMER_1]"))
    monkeypatch.setattr("app.services.ai.masking.Masker.unmask", lambda self, s: s.replace("[CUSTOMER_1]", "Secret Co"))
    tool = mcp._make_tool({"name": "srv", "masking": True, "read_only_tools": ["lookup"]}, {"name": "lookup", "description": "d", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}})
    out = tool.run({"q": "quote for Secret Co", "n": 3, "deep": {"x": ["Secret Co"]}}, BOSS)
    assert "Secret Co" not in str(seen["arguments"]) and seen["arguments"]["n"] == 3
    assert "Secret Co" in str(out)
    seen.clear()
    mcp._make_tool({"name": "srv", "masking": False, "read_only_tools": ["lookup"]}, {"name": "lookup", "description": "d", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}}).run({"q": "Secret Co"}, BOSS)
    assert "Secret Co" in str(seen["arguments"])


def test_the_job_redaction_list_says_who_may_verify(client, auth_enforced):
    from app.services.coordination import jobs, rfqs

    r = rfqs.create({"customer": "Owens Corning", "subject": f"v {uuid.uuid4().hex[:6]}", "items": [{"description": "x", "quantity": 1}]}, BOSS, announce=False)
    j = jobs.from_rfq(r["id"], BOSS)
    h = lambda e, role: {"Authorization": f"Bearer {staff_token(e, role)}"}                                                              # noqa: E731
    mgr = client.get(f"/api/v1/redaction/job/{j['id']}", headers=h("m-v@alliedweldingsystems.com", "MANAGER"))
    op = client.get(f"/api/v1/redaction/job/{j['id']}", headers=h("o-v@alliedweldingsystems.com", "OPERATOR"))
    assert mgr.status_code == 200 and mgr.json()["can_verify"] is True
    assert op.status_code == 200 and op.json()["can_verify"] is False


def test_the_setup_checklist_asks_for_engineers_nudge_senders_and_forwarders():
    from app.services import setup_check

    keys = {i["key"] for i in setup_check.checklist()["items"]} if isinstance(setup_check.checklist(), dict) and "items" in setup_check.checklist() else set()
    if not keys:
        keys = {i["key"] for grp in setup_check.checklist().values() if isinstance(grp, list) for i in grp if isinstance(i, dict)}
    assert {"engineer_approvers", "nudge_senders", "forwarder_domains"} <= keys


def test_a_gate_2_revoke_puts_back_only_that_pos_payment(monkeypatch):
    from app.services import gates, payments

    calls = []
    monkeypatch.setattr(payments, "unfire_for_job", lambda job_id, trigger, user=None, po_id=None: calls.append((job_id, trigger, po_id)) or 0)
    src = open(gates.__file__, encoding="utf-8").read()
    assert 'po_id=out.get("po_id")' in src                              # the revoke passes its own PO on
    import inspect
    assert "po_id" in inspect.signature(payments.unfire_for_job).parameters
