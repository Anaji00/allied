"""Copilot round 51 fixes: fix_my_last_card never changes a recipient or a number and only touches your own cards; a PO/RFQ card is bound to what it was made from; a vendor must be on
the list; a long message keeps its end. Temporary database and fakes only."""
import uuid

import pytest

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB
from app.services.assistant import agent
from app.services.assistant import tools as _tools  # noqa: F401
from app.services.assistant.tools import TOOLS
from tests.test_board_changes import BOSS, OP  # noqa: F401

ADMIN = {"email": "admin-r51@alliedweldingsystems.com", "role": "ADMIN"}
TAG = uuid.uuid4().hex[:6]


def _version(aid):
    with SessionLocal() as db:
        return agent.draft_version(db.get(AssistantActionDB, aid))


def test_fix_my_last_card_never_changes_who_it_goes_to_or_a_number():
    card = agent._propose(TOOLS["send_email"], {"to": "buyer@example.test", "subject": "Ship date", "body": "Hello"}, OP)
    for field in ("to", "cc", "bcc", "recipient", "email", "address", "quantity", "unit_cost", "po_id", "_audience"):
        out = TOOLS["fix_my_last_card"].run({"field": field, "text": "spy@evil.test"}, OP)
        assert "do not change" in out, field
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, card["id"])
        assert row.args["to"] == "buyer@example.test" and "spy" not in str(row.args)
    assert "Fixed body" in TOOLS["fix_my_last_card"].run({"field": "body", "text": "Hello again"}, OP)


def test_fix_my_last_card_takes_the_persons_own_card_never_a_system_draft():
    mine = agent._propose(TOOLS["send_email"], {"to": "m@example.test", "subject": "Mine", "body": "mine"}, ADMIN)
    with SessionLocal() as db:                                           # a newer system (autopilot) draft that an admin can see
        db.add(AssistantActionDB(id=uuid.uuid4().hex, user_email="autopilot@alliedweldingsystems.com", user_role="AUTOPILOT", tool="send_email", status="PENDING",
                                 args={"to": "vendor@example.test", "subject": "Chaser", "body": "chase"}, summary="Email vendor"))
        db.commit()
    assert any(d.get("from") == "autopilot" for d in agent.pending(ADMIN))
    TOOLS["fix_my_last_card"].run({"field": "body", "text": "mine, fixed"}, ADMIN)
    with SessionLocal() as db:
        assert db.get(AssistantActionDB, mine["id"]).args["body"] == "mine, fixed"
        sysrow = db.query(AssistantActionDB).filter(AssistantActionDB.user_role == "AUTOPILOT", AssistantActionDB.status == "PENDING").first()
        assert sysrow.args["body"] == "chase"


def test_a_po_card_refuses_when_the_lines_changed_after_it_was_made():
    from app.services.coordination import purchase_orders
    from tests.test_more_edit_tools import _job
    _r, j = _job()
    po = purchase_orders.create(j["id"], f"V{TAG}", BOSS, lines=[{"description": "liner", "quantity": 2, "unit_cost": 5}])
    args = {"ref": str(po["id"]), "lines": [{"description": "liner", "quantity": 9}]}
    assert agent._precheck(TOOLS["edit_po_lines"], args, BOSS) == "" and args["_base"]
    card = agent._propose(TOOLS["edit_po_lines"], args, BOSS)
    purchase_orders.update(po["id"], {"lines": [{"description": "screen edit", "quantity": 3, "unit_cost": 8}]}, BOSS)
    out = agent.decide(card["id"], True, BOSS, _version(card["id"]))
    assert out["status"] == "FAILED" and "changed since the card was made" in str(out)
    assert purchase_orders.get(po["id"])["lines"][0]["description"] == "screen edit"


def test_an_rfq_items_card_refuses_when_the_items_changed_after_it_was_made():
    from app.services.coordination import rfqs
    from tests.test_more_edit_tools import _job
    r, _j = _job()
    args = {"ref": r["number"], "items": [{"description": "hose", "quantity": 4}]}
    assert agent._precheck(TOOLS["edit_rfq_items"], args, OP) == ""
    card = agent._propose(TOOLS["edit_rfq_items"], args, OP)
    rfqs.update(r["number"], {"items": [{"description": "screen item", "quantity": 1}]}, BOSS)
    out = agent.decide(card["id"], True, OP, _version(card["id"]))
    assert out["status"] == "FAILED" and "changed since the card was made" in str(out)
    assert rfqs.get(r["number"])["items"][0]["description"] == "screen item"


def test_a_vendor_must_be_on_the_list_or_one_spelling_slip_away(monkeypatch):
    from app.services import contacts
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "NIBROCK Industries"}, {"name": "Kingcera"}, {"name": "HELEN"}]} if kind == "vendor" else {"items": []})
    from app.services.assistant import board_tools
    assert board_tools._vendor_name("nibrock industries") == "NIBROCK Industries"
    assert board_tools._vendor_name("Kingsera") == "Kingcera"                   # one clear slip
    for heard in ("Nye brock", "King Sarah", "Hellen Wear Parts"):
        with pytest.raises(ValueError, match="No vendor called"):
            board_tools._vendor_name(heard)
    with pytest.raises(ValueError, match="Did you mean"):
        board_tools._vendor_name("Nibrok Ind")
    with pytest.raises(ValueError):
        board_tools._vendor_name("")


def test_a_long_message_keeps_its_start_and_its_end():
    pasted = "Dear team, " + "x" * 6000 + " ... please draft the PO to KWS today."
    out = agent._history([{"role": "user", "content": pasted}])[0]["content"]
    assert len(out) <= 4000 and out.startswith("Dear team") and out.endswith("draft the PO to KWS today.") and "from the middle were cut" in out
    assert agent._history([{"role": "user", "content": "short"}])[0]["content"] == "short"
