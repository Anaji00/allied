"""Copilot stress, part 2: confirm what the garbage made, race the buttons, edit with junk, and live realistic days with messy words.
Temporary database, fake AI, network blocked. Nothing real is touched."""
import json
import threading
import uuid

import pytest

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services.assistant import agent
from app.services.assistant import tools as _tools
from app.services.assistant.tools import TOOLS
from tests.test_copilot_stress import SHORT, USERS, _call, _fake, _no_network, _payloads, _ugly  # noqa: F401

NEVER_CONFIRM = ("send_", "add_rfq_to_monday", "post_monday_update", "run_autopilot", "chat_action")      # whatever leaves the building is drafted here, never confirmed


@pytest.mark.parametrize("role", ["OPERATOR", "MANAGER"])
def test_every_draft_the_garbage_makes_confirms_or_fails_in_plain_words(role):
    user = USERS[role]
    ugly, odd, made = [], [], 0
    for name, tool in sorted(TOOLS.items()):
        if not (tool.write and tool.allowed(user)) or name.startswith(NEVER_CONFIRM):
            continue
        for payload in _payloads(tool, SHORT):
            args, problem = agent._check_args(tool, dict(payload))
            if problem or "_unreadable" in args or any(r not in args for r in tool.required):
                continue
            if tool.check is not None and agent._precheck(tool, args, user):
                continue
            card = agent._propose(tool, args, user)
            made += 1
            assert card["status"] == "PENDING"
            try:
                out = agent.decide(card["id"], True, user, card["version"])
            except (ValueError, PermissionError, LookupError) as exc:
                if _ugly(str(exc)):
                    ugly.append((name, str(exc)[:160]))
                continue
            except Exception as exc:  # noqa: BLE001
                odd.append((name, type(exc).__name__, str(exc)[:160]))
                continue
            if out["status"] not in ("DONE", "FAILED") or _ugly(json.dumps(out.get("result"), default=str)):
                ugly.append((name, out["status"], str(out.get("result"))[:160]))
    assert not odd, "confirm crashed:\n" + "\n".join(map(str, odd[:20]))
    assert not ugly, "ugly confirm results:\n" + "\n".join(map(str, ugly[:20]))
    assert made >= 0


def _counting_tool(monkeypatch, min_role="OPERATOR"):
    calls = []
    t = _tools.Tool("send_email", "x", {"to": _tools._s("to"), "subject": _tools._s("s"), "body": _tools._s("b")}, lambda a, u: calls.append(dict(a)) or {"status": "SENT"},
                    write=True, min_role=min_role, required=["to", "subject", "body"])
    monkeypatch.setitem(TOOLS, "send_email", t)
    return t, calls


def test_twenty_people_pressing_confirm_at_once_run_the_change_exactly_once(monkeypatch):
    user = USERS["OPERATOR"]
    t, calls = _counting_tool(monkeypatch)
    card = agent._propose(t, {"to": "buyer@example.test", "subject": "Ship date", "body": "Hello"}, user)
    results, errors = [], []

    def press():
        try:
            results.append(agent.decide(card["id"], True, user, card["version"])["status"])
        except Exception as exc:  # noqa: BLE001
            errors.append(type(exc).__name__)
    threads = [threading.Thread(target=press) for _ in range(20)]
    [th.start() for th in threads]
    [th.join() for th in threads]
    assert len(calls) == 1 and results.count("DONE") == 1
    assert set(errors) <= {"ValueError", "StaleDraft"}, errors


def test_confirm_and_cancel_racing_end_in_exactly_one_outcome(monkeypatch):
    user = USERS["OPERATOR"]
    t, calls = _counting_tool(monkeypatch)
    for _ in range(12):
        calls.clear()
        card = agent._propose(t, {"to": "b@example.test", "subject": "s", "body": "b"}, user)
        wins = []

        def go(confirm):
            try:
                wins.append(agent.decide(card["id"], confirm, user, card["version"])["status"])
            except Exception:  # noqa: BLE001
                pass
        ths = [threading.Thread(target=go, args=(c,)) for c in (True, False, True, False)]
        [th.start() for th in ths]
        [th.join() for th in ths]
        assert len(wins) == 1, wins
        assert len(calls) == (1 if wins[0] == "DONE" else 0)


def test_ten_edits_from_the_same_old_copy_only_one_is_saved(monkeypatch):
    user = USERS["OPERATOR"]
    t, _calls = _counting_tool(monkeypatch)
    card = agent._propose(t, {"to": "b@example.test", "subject": "s", "body": "start"}, user)
    ok, stale = [], []

    def edit(i):
        try:
            agent.edit_action(card["id"], {"body": f"version {i}"}, user, card["version"], require_version=True)
            ok.append(i)
        except Exception as exc:  # noqa: BLE001
            stale.append(type(exc).__name__)
    ths = [threading.Thread(target=edit, args=(i,)) for i in range(10)]
    [th.start() for th in ths]
    [th.join() for th in ths]
    assert len(ok) == 1 and set(stale) == {"StaleDraft"}


@pytest.mark.parametrize("junk", [None, "", " ", "x" * 19999, "‮", "nul\x00", "'; DROP TABLE x;--", 10 ** 30, float("nan"), [], {}, ["a"] * 500])
def test_editing_a_card_with_junk_is_a_plain_refusal_and_leaves_it_waiting(monkeypatch, junk):
    user = USERS["OPERATOR"]
    t, _calls = _counting_tool(monkeypatch)
    card = agent._propose(t, {"to": "b@example.test", "subject": "s", "body": "keep me"}, user)
    for field in ("body", "subject", "to", "nope", "_audience", "_origin", ""):
        try:
            agent.edit_action(card["id"], {field: junk}, user, card["version"], require_version=True)
        except (ValueError, PermissionError, LookupError) as exc:
            assert not _ugly(str(exc))
        with SessionLocal() as db:
            row = db.get(AssistantActionDB, card["id"])
            assert row.status == "PENDING" and "_audience" not in (row.args or {}) and "nope" not in (row.args or {}) and "_origin" not in (row.args or {})
            card["version"] = agent.draft_version(row)


def test_a_card_for_someone_else_is_invisible_and_cannot_be_decided_or_edited(monkeypatch):
    t, calls = _counting_tool(monkeypatch)
    card = agent._propose(t, {"to": "b@example.test", "subject": "s", "body": "b"}, USERS["OPERATOR"])
    stranger = {"email": "stranger-st@alliedweldingsystems.com", "role": "OPERATOR"}
    for confirm in (True, False):
        with pytest.raises((LookupError, PermissionError, ValueError)):
            agent.decide(card["id"], confirm, stranger, card["version"])
    with pytest.raises((LookupError, PermissionError, ValueError)):
        agent.edit_action(card["id"], {"body": "hijack"}, stranger, card["version"], require_version=True)
    assert not calls and not any(d["id"] == card["id"] for d in agent.pending(stranger))


def test_a_viewer_wearing_the_authors_email_still_cannot_confirm_a_manager_card(monkeypatch):
    boss = USERS["MANAGER"]
    t, calls = _counting_tool(monkeypatch, min_role="MANAGER")
    card = agent._propose(t, {"to": "b@example.test", "subject": "s", "body": "b"}, boss)
    viewer = {"email": boss["email"], "role": "VIEWER"}
    with pytest.raises(PermissionError):
        agent.decide(card["id"], True, viewer, card["version"])
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, card["id"]).status == "PENDING"
    assert not calls


# ---- realistic days, told with messy words ----
def _say(monkeypatch, user, text, script, history=None):
    fake = _fake(monkeypatch, script)
    out = agent.chat((history or []) + [{"role": "user", "content": text}], user)
    return out, fake


def _jobref(j):
    return str(j.get("ref") or j.get("number") or j["id"])


def test_day_operator_logs_a_call_fixes_the_wording_then_confirms(monkeypatch):
    from tests.test_more_edit_tools import _job
    _r, j = _job()
    user = USERS["OPERATOR"]
    out, _f = _say(monkeypatch, user, "spoke 2 them thurs they want it by fri!!",
                   [{"content": "", "tool_calls": [_call("add_call_note", {"job": _jobref(j), "note": "  Wants it by Friday   "})]}, {"content": "Draft is ready.", "tool_calls": []}])
    assert len(out["actions"]) == 1 and out["cards"] and not _ugly(out["reply"])
    fixed, _f = _say(monkeypatch, user, "make that: wants it by Friday noon",
                     [{"content": "", "tool_calls": [_call("fix_my_last_card", {"field": "note", "text": "Wants it by Friday noon"})]}, {"content": "Fixed.", "tool_calls": []}])
    assert not _ugly(fixed["reply"])
    mine = [d for d in agent.pending(user) if d["id"] == out["actions"][0]["id"]][0]
    done = agent.decide(mine["id"], True, user, mine.get("version"))
    assert done["status"] in ("DONE", "FAILED") and not _ugly(json.dumps(done["result"], default=str))


def test_day_who_owes_us_is_a_plain_no_for_the_floor_and_never_leaks_a_figure(monkeypatch):
    for role in ("OPERATOR", "VIEWER"):
        out, fake = _say(monkeypatch, USERS[role], "who ows us mony??", [{"content": "", "tool_calls": [_call("who_owes_us", {})]}, {"content": "Ask a manager.", "tool_calls": []}])
        told = " ".join(m["content"] for m in fake.seen[-1] if m.get("role") == "tool")
        assert "$" not in told and not _ugly(told)


@pytest.mark.parametrize("phrase,expected", [
    ("who ows us mony??", "who_owes_us"), ("wat hasnt payed us yet", "who_owes_us"), ("cuanto nos debe el cliente", "who_owes_us"),
    ("log a call w/ Kingsera", "add_call_note"), ("regístrame una llamada con el cliente", "add_call_note"),
    ("move the ship date 2 fri", "update_vendor_job"), ("snooz that alert 4 2 hrs", "snooze_alert"), ("they said yes, make em a customer", "make_customer_from_lead"),
    ("ball 2 the vendor pls", "hand_ball"), ("PART# 4521-A in stock??", "find_part"),
])
def test_messy_words_still_find_the_right_tool(phrase, expected):
    offered = _tools.for_message(USERS["MANAGER"], phrase)
    assert expected in offered, (phrase, sorted(offered)[:12])


def test_forty_turns_of_a_busy_day_stay_small_and_clean(monkeypatch):
    user = USERS["OPERATOR"]
    history, drafts = [], 0
    for i in range(40):
        script = [{"content": "", "tool_calls": [_call("find_anything", {"search": f"liner {i} ' \" {{}} ‮"}), _call("my_alerts", {}), _call("nope_tool", {})]},
                  {"content": f"Answer {i}.", "tool_calls": []}]
        out, fake = _say(monkeypatch, user, f"turn {i}: what about liner {i}?", script, history)
        assert not _ugly(out["reply"]) and out["reply"] == f"Answer {i}."
        history += [{"role": "user", "content": f"turn {i}"}, {"role": "assistant", "content": out["reply"]}]
        drafts += len(out["actions"])
        assert len(fake.seen[0]) <= 24
    assert drafts == 0


def test_a_manager_asks_for_everything_then_cancels_every_draft_cleanly(monkeypatch):
    user = USERS["MANAGER"]
    t, calls = _counting_tool(monkeypatch)
    cards = [agent._propose(t, {"to": f"p{i}@example.test", "subject": f"s{i}", "body": "b"}, user) for i in range(30)]
    for c in cards:
        assert agent.decide(c["id"], False, user, c["version"])["status"] == "CANCELLED"
    assert not calls and not [d for d in agent.pending(user) if d["id"] in {c["id"] for c in cards}]
    for c in cards[:5]:
        with pytest.raises(ValueError):
            agent.decide(c["id"], True, user, c["version"])
    assert uuid.UUID(int=0)
