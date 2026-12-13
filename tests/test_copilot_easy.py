"""The copilot made easier: find anything (with a close-spelling fallback), every answer lists its sources, a call can be logged from chat,
and an operator never reads PO prices back in a confirm card. Fake AI, fake search and contacts; temporary database only."""
import uuid

import pytest

from app.config import settings
from app.services import contacts, search
from app.services.assistant import agent, find_tools, tools
from tests.test_adversary_copilot import ScriptedAI, _call  # noqa: F401
from tests.test_board_changes import BOSS, OP  # noqa: F401

VIEWER = {"email": "viewer-easy@alliedweldingsystems.com", "role": "VIEWER"}


def _hit(kind, title, ref):
    return {"type": kind, "title": title, "sub": "open", "ref": ref, "link": f"/x/{ref}", "where": "Somewhere"}


@pytest.fixture()
def fake_search(monkeypatch):
    seen = []

    def fake(q, limit=8, staff=True, manager=False):
        seen.append((q, staff))
        hits = [_hit("job", "JOB-1 Acme Steel liners", "JOB-1")] if "acme steel" in q.casefold() else []
        return {"query": q, "total": len(hits), "groups": [{"type": "job", "label": "Jobs", "hits": hits}] if hits else []}

    monkeypatch.setattr(search, "search", fake)
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "Acme Steel"}, {"name": "Beta Foundry"}]} if kind == "customer" else {"items": [{"name": "HELEN"}]})
    return seen


def test_find_anything_exact_has_source_and_card(fake_search):
    tools.start_cards()
    out = find_tools.find_anything({"search": "Acme Steel"}, OP)
    assert "JOB-1" in out and "Source:" in out
    assert tools.take_cards()[0]["buttons"][0]["href"] == "/x/JOB-1"


def test_find_anything_close_spelling_is_said_not_hidden(fake_search):
    out = find_tools.find_anything({"search": "Acme Stel"}, OP)
    assert "close spelling" in out and "Acme Steel" in out


def test_find_anything_two_close_names_asks(monkeypatch, fake_search):
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "Acme Steel"}, {"name": "Acme Steal Inc."}]})
    out = find_tools.find_anything({"search": "Acme Stel"}, OP)
    assert "Did you mean" in out and "JOB-1" not in out


def test_find_anything_viewer_is_not_staff_and_needs_letters(fake_search):
    find_tools.find_anything({"search": "acme steel"}, VIEWER)
    assert fake_search[-1][1] is False
    with pytest.raises(ValueError):
        find_tools.find_anything({"search": "a"}, OP)


def test_find_anything_always_offered_and_listed_in_chat(fake_search, monkeypatch):
    assert "find_anything" in tools.for_message(VIEWER, "hello")
    fake = ScriptedAI([_call("find_anything", search="acme steel"), {"content": "Found JOB-1.", "tool_calls": []}])
    monkeypatch.setattr(agent, "get_provider", lambda: fake)
    monkeypatch.setattr(settings, "ASSISTANT_ENABLED", True)
    out = agent.chat([{"role": "user", "content": "find acme steel"}], VIEWER)
    assert out["sources"] == ["Allied records (search)"]


def test_changes_are_not_sources():
    assert agent.sources_of([{"tool": "log_rfq", "ok": True, "proposed": True}, {"tool": "vendor_status", "ok": False}]) == []


def test_call_note_is_offered_to_operators_not_viewers():
    assert "add_call_note" in tools.for_user(OP) and "add_call_note" not in tools.for_user(VIEWER)
    assert "add_call_note" in tools.for_message(OP, "I spoke to them, log a call")


def test_call_note_card_resolves_words_to_the_job(monkeypatch):
    from app.services.assistant import board_tools
    from app.services.coordination import jobs

    monkeypatch.setattr(board_tools, "_job_ref", lambda t: "JOB-7")
    monkeypatch.setattr(jobs, "get", lambda ref, staff=False: {"ref": "JOB-7", "rfq": {"number": "RFQ-1"}})
    a = {"job": "acme liners", "note": "Wants it by Friday"}
    tools.TOOLS["add_call_note"].check(a, OP)
    assert a["job"] == "JOB-7"
    monkeypatch.setattr(jobs, "get", lambda ref, staff=False: {"ref": "JOB-7", "rfq": None})
    with pytest.raises(ValueError):
        tools.TOOLS["add_call_note"].check(dict(a), OP)


LINES = [{"description": "Liner", "quantity": 4, "unit_cost": "123.45", "amount": "493.80"}]


def test_operator_confirm_card_and_lists_hide_po_prices():
    tool = tools.TOOLS["edit_po_lines"]
    args = {"ref": "1", "lines": LINES}
    card = agent._propose(tool, args, OP)
    assert "123.45" not in card["summary"] and "Liner" in card["summary"]
    mine = [p for p in agent.pending(OP) if p["id"] == card["id"]][0]
    assert "123.45" not in str(mine["args"]) and "123.45" not in mine["summary"]
    assert "unit_cost" not in str(mine["args"])


def test_manager_still_sees_po_prices():
    card = agent._propose(tools.TOOLS["edit_po_lines"], {"ref": "2", "lines": LINES}, BOSS)
    assert "123.45" in card["summary"]
    mine = [p for p in agent.pending(BOSS) if p["id"] == card["id"]][0]
    assert "123.45" in str(mine["args"])


def test_operator_edit_keeps_prices_in_the_stored_draft_but_not_in_the_reply():
    card = agent._propose(tools.TOOLS["edit_po_lines"], {"ref": "3", "lines": LINES}, OP)
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        assert db.get(AssistantActionDB, card["id"]).args["lines"][0]["unit_cost"] == "123.45"     # what runs on confirm is the full draft


def test_quick_page_sends_back_the_version_it_showed(client, monkeypatch):
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB
    from app.services.assistant import quick

    monkeypatch.setattr(settings, "AUTOPILOT_REVIEWER_EMAILS", "boss-q@alliedweldingsystems.com")
    aid = uuid.uuid4().hex
    with SessionLocal() as db:
        db.add(AssistantActionDB(id=aid, user_email="boss-q@alliedweldingsystems.com", user_role="MANAGER", tool="send_email",
                                 args={"to": "a@b.com", "subject": "S", "body": "B"}, summary="Send email"))
        db.commit()
    t = quick.token(aid, "boss-q@alliedweldingsystems.com")
    page = client.get(f"/api/v1/assistant/quick/{aid}", params=t)
    assert page.status_code == 200 and "name='v'" in page.text
    with SessionLocal() as db:                                          # someone edits the draft after the page was opened
        row = db.get(AssistantActionDB, aid)
        row.args = {**row.args, "body": "CHANGED"}
        db.commit()
    v = page.text.split("name='v' value='")[1].split("'")[0]
    done = client.post(f"/api/v1/assistant/quick/{aid}", data={**t, "decision": "send", "v": v})
    assert done.status_code == 409
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, aid).status == "PENDING"


class _Cite:
    source_id = "catalog.csv"


class _Answer:
    def __init__(self, text):
        self.answer, self.citations = text, [_Cite()]


@pytest.mark.parametrize("who,leaks", [(VIEWER, False), (OP, False), (BOSS, True)])
def test_knowledge_answers_hide_costs_from_roles_that_cannot_see_money(monkeypatch, who, leaks):
    from app.services.rag_service import rag_service

    monkeypatch.setattr(rag_service, "answer_query", lambda req: _Answer("SKU W-1. List Price: $345. Standard Cost: $210."))
    out = tools.search_knowledge({"question": "price of W-1"}, who)
    assert ("$210" in out) is leaks
    if not leaks:
        assert "cannot see" in out


def test_knowledge_list_price_still_answers_for_viewers(monkeypatch):
    from app.services.rag_service import rag_service

    monkeypatch.setattr(rag_service, "answer_query", lambda req: _Answer("SKU W-1. List Price: $345."))
    assert "$345" in tools.search_knowledge({"question": "list price of W-1"}, VIEWER)


# ---------------------------------------------------------------- add a contact / customer from chat, voice and push versions


def test_add_customer_card_then_confirm_adds_it(monkeypatch):
    from app.core.container import get_entity_matcher

    tool = tools.TOOLS["add_anything"]
    args = {"kind": "new contact", "fields": {"customer": "Zeta Mining Co", "contact": "Pat Lee", "email": "pat@zeta.test"}}
    tool.check(args, OP)
    assert args["kind"] == "customer"
    card = agent._propose(tool, args, OP)
    assert "Zeta Mining Co" in card["summary"] and "$" not in card["summary"]
    out = agent.decide(card["id"], True, OP, card["version"])
    assert out["status"] == "DONE", out
    assert any(r.get("customer_name") == "Zeta Mining Co" and r.get("email") == "pat@zeta.test" for r in get_entity_matcher().customers_cache.values())


def test_add_customer_refuses_duplicate_bad_email_and_board():
    tool = tools.TOOLS["add_anything"]
    first = next(iter(__import__("app.core.container", fromlist=["x"]).get_entity_matcher().customers_cache.values()))["customer_name"]
    with pytest.raises(ValueError):
        tool.check({"kind": "customer", "fields": {"customer": first}}, OP)
    with pytest.raises(ValueError):
        tool.check({"kind": "customer", "fields": {"customer": "Nu Co", "email": "not an email"}}, OP)
    with pytest.raises(ValueError):
        tool.check({"kind": "customer", "fields": {"customer": "Nu Co"}, "board": "x"}, OP)
    with pytest.raises(ValueError):
        tool.check({"kind": "customer", "fields": {}}, OP)


def test_viewer_cannot_add_a_customer():
    assert "add_anything" not in tools.for_user(VIEWER)


def test_chat_cards_carry_the_draft_version():
    card = agent._propose(tools.TOOLS["update_rfq"], {"rfq": "RFQ-9", "note": "hi"}, OP)
    assert agent._plan_cards([card])[0]["version"] == card["version"]


def test_voice_confirm_without_the_version_is_held_and_a_stale_one_is_refused():
    from app.services.assistant import voice

    card = agent._propose(tools.TOOLS["update_rfq"], {"rfq": "RFQ-9", "note": "hi"}, OP)
    held = voice._decide_by_voice([card["id"]], "confirm", "yes", OP)
    assert held["held"] and not held["done"]
    stale = voice._decide_by_voice([card["id"]], "confirm", "yes", OP, {card["id"]: "0" * 12})
    assert stale["done"][0]["status"] == "SKIPPED" and "changed" in stale["done"][0]["error"]


def test_voice_cancel_needs_no_version():
    from app.services.assistant import voice

    card = agent._propose(tools.TOOLS["update_rfq"], {"rfq": "RFQ-9", "note": "cancel me"}, OP)
    out = voice._decide_by_voice([card["id"]], "cancel", "no", OP)
    assert out["done"][0]["status"] == "CANCELLED"


def test_push_send_button_carries_the_draft_version(monkeypatch):
    import httpx

    from app.services.assistant import quick

    aid = uuid.uuid4().hex
    from app.core.database import SessionLocal
    from app.models.db_models import AssistantActionDB

    with SessionLocal() as db:
        row = AssistantActionDB(id=aid, user_email="r@alliedweldingsystems.com", user_role="AUTOPILOT", tool="send_email", args={"to": "a@b.com", "subject": "S", "body": "B"}, summary="s")
        db.add(row)
        db.commit()
        ver = agent.draft_version(row)
    sent = []
    monkeypatch.setattr(settings, "AUTOPILOT_PUSH_DRAFTS", True)
    monkeypatch.setattr(settings, "NTFY_URL", "http://ntfy.test")
    monkeypatch.setattr(settings, "NTFY_TOPIC", "t")
    monkeypatch.setattr(settings, "NTFY_TOKEN", "tok")
    monkeypatch.setattr(settings, "APP_BASE_URL", "https://allied.example.test")
    from app.services.coordination import notify

    monkeypatch.setattr(notify, "_quiet", lambda: False)
    monkeypatch.setattr(httpx, "post", lambda url, json=None, headers=None, timeout=0: sent.append(json) or type("R", (), {"status_code": 200})())
    assert quick.push_draft(aid, "s", "r@alliedweldingsystems.com") == "sent"
    body = next(a for a in sent[0]["actions"] if a["action"] == "http")["body"]
    assert f"v={ver}" in body


@pytest.mark.parametrize("typed,names,close", [
    ("IKO Southeast Inc.", ["IKO Southwest Inc."], []),
    ("IKO Southwest", ["IKO Southeast Inc."], []),
    ("Plant 1 Cement", ["Plant 2 Cement"], []),
    ("North Mill", ["South Mill"], []),
    ("Acme Stel", ["Acme Steel"], ["Acme Steel"]),
    ("Acme Steel", ["Acme Steel Inc."], ["Acme Steel Inc."]),
    ("IKO Soutwest", ["IKO Southeast Inc.", "IKO Southwest Inc."], ["IKO Southwest Inc."]),
    ("Midlothan Cement", ["Midlothian Cement"], ["Midlothian Cement"]),
    ("Ohio", ["Ohlo Valley Steel", "Beta Foundry"], []),
])
def test_close_names_never_treats_a_different_site_as_a_typo(typed, names, close):
    assert find_tools.close_names(typed, names) == close


def test_a_swapped_direction_word_never_shows_the_other_companys_records(monkeypatch):
    seen = []

    def fake(q, limit=8, staff=True, manager=False):
        seen.append(q)
        hit = _hit("job", "JOB-9 IKO Southwest liners", "JOB-9")
        return {"query": q, "total": 1, "groups": [{"type": "job", "label": "Jobs", "hits": [hit]}]} if "southwest" in q.casefold() else {"query": q, "total": 0, "groups": []}

    monkeypatch.setattr(search, "search", fake)
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "IKO Southwest Inc."}]} if kind == "customer" else {"items": []})
    out = find_tools.find_anything({"search": "IKO Southeast Inc."}, BOSS)
    assert "JOB-9" not in out and "Nothing matches" in out and seen == ["IKO Southeast Inc."]
