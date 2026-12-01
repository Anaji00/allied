"""Round 4 walk: twenty everyday office requests, as an operator, a manager and a viewer. For each: the right tool is offered to the roles that may use it, and is not offered
(or says no in words) to those that may not. The AI is faked elsewhere; this checks what the copilot is able to do, with temporary data only."""
import pytest

from app.services.assistant import tools as _t  # noqa: F401
from app.services.assistant.tools import TOOLS, for_message
from tests.test_board_changes import BOSS, OP  # noqa: F401

VIEWER = {"email": "viewer-walk@alliedweldingsystems.com", "role": "VIEWER"}

# request, tools of which at least one must be offered to anyone allowed to use it
WALK = [
    ("Find job 4521", ["find_anything", "job_detail"]),
    ("Where is the Acme order?", ["find_anything", "find_orders"]),
    ("What's late this week?", ["schedule_status", "vendor_status", "my_alerts"]),
    ("Add a new customer Acme Steel, contact Jo, jo@acme.com", ["add_anything"]),
    ("Add a contact for Beta Foundry", ["add_anything"]),
    ("Draft a reply to KWS about the delay", ["save_email_draft"]),
    ("Log a call with Beta Foundry, they want pricing by Friday", ["add_call_note"]),
    ("Change the ETA on shipment 12 to Friday", ["update_shipment", "edit_record"]),
    ("Move the due date on RFQ-12 to next Tuesday", ["update_rfq", "edit_record"]),
    ("What is the margin on order 9?", ["order_detail"]),
    ("What is part LNR-12 and where is it used?", ["find_part"]),
    ("Snooze this alert for two days", ["snooze_alert"]),
    ("Hand the ball on JOB-7 to helen@alliedweldingsystems.com", ["hand_ball"]),
    ("Make the quantity on the PO 8 instead of 6", ["edit_po_lines"]),
    ("Fix the email address on Acme", ["edit_record"]),
    ("Start a job for Acme from the liner quote", ["add_anything"]),
    ("Put RFQ-12 on monday", ["put_on_monday"]),
    ("Compare the drawings on JOB-7", ["compare_drawings"]),
    ("Who is our contact at Beta Foundry?", ["find_anything"]),
    ("Did the vendor confirm the ship date?", ["vendor_status"]),
]


@pytest.mark.parametrize("who", [OP, BOSS, VIEWER], ids=["operator", "manager", "viewer"])
@pytest.mark.parametrize("text,wanted", WALK, ids=[w[0][:28] for w in WALK])
def test_the_right_tool_is_offered_to_whoever_may_use_it(who, text, wanted):
    offered = for_message(who, text)
    may = [n for n in wanted if TOOLS[n].allowed(who) and TOOLS[n].offered]
    if may:
        assert any(n in offered for n in may), f"{text!r}: none of {may} offered to {who['role']}"
    else:
        assert not any(n in offered for n in wanted if TOOLS[n].write), f"{text!r}: a write tool offered to {who['role']} who may not use it"


# ---------------------------------------------------------------- behaviour, one step, no money for the wrong role
import uuid

from app.core.database import SessionLocal
from app.models.db_models import ShipmentDB
from app.services.assistant import agent, platform_tools

_W = uuid.uuid4().hex[:6]


def _shipment(ref):
    with SessionLocal() as db:
        s = ShipmentDB(reference=ref, forwarder="Kuehne", origin="Ningbo", destination="Houston", status="BOOKED", eta_current="2026-12-20")
        db.add(s)
        db.commit()
        return s.id


def test_change_a_date_from_words_is_one_step():
    sid = _shipment(f"WLK{_W} Ningbo")
    args = {"kind": "shipment", "ref": f"wlk{_W}", "field": "eta", "text": "2026-12-28"}
    assert agent._precheck(TOOLS["edit_record"], args, OP) == ""          # the words found the one shipment, as the loop checks before it asks
    assert args["ref"] == str(sid) and args["text"] == "2026-12-28"
    card = agent._propose(TOOLS["edit_record"], args, OP)
    assert card["tool"] == "edit_record" and "28 Dec 2026" in card["summary"]


def test_change_a_date_with_two_matches_asks_which_and_with_none_says_so():
    _shipment(f"TWN{_W} A")
    _shipment(f"TWN{_W} B")
    two = agent._precheck(TOOLS["edit_record"], {"kind": "shipment", "ref": f"twn{_W}", "field": "eta", "text": "2026-12-28"}, OP)
    assert "Several shipments match" in two and "Ask the user which" in two
    none = agent._precheck(TOOLS["edit_record"], {"kind": "shipment", "ref": "zzqq-nothing", "field": "eta", "text": "2026-12-28"}, OP)
    assert "No shipment matches" in none


def test_reconciliation_amounts_are_for_managers(monkeypatch):
    from app.services.reconciliation_service import reconciliation_service
    row = {"invoice_number": "INV-9", "vendor_name": "ZIBO", "reconciliation_status": "VARIANCE", "cost_variance_amount": "4321.55"}
    monkeypatch.setattr(reconciliation_service, "get_reconciliation_history", lambda limit=10: [row])
    assert "4321.55" in platform_tools.reconciliation_recent({}, BOSS)
    for who in (OP, VIEWER):
        out = platform_tools.reconciliation_recent({}, who)
        assert "4321" not in out and "INV-9" in out and "difference" in out


def test_sage_lookup_hides_costs_from_operators(monkeypatch):
    from app.services import sage_odbc

    class _R:
        def __init__(self, m): pass
        get_customer = get_vendor = lambda self, i: None
        def get_inventory_item(self, i): return {"item_id": i, "description": "Liner", "unit_cost": "210.00", "list_price": "345.00", "stock": 4}
    monkeypatch.setattr(sage_odbc, "SageODBCReader", _R)
    from app.services.assistant import tools
    assert "210.00" in tools.sage_lookup({"kind": "item", "id": "L1"}, BOSS)
    out = tools.sage_lookup({"kind": "item", "id": "L1"}, OP)
    assert "210" not in out and "345" not in out and "Liner" in out


def test_order_margin_is_answered_for_a_manager_and_declined_in_words_for_an_operator():
    from app.models.db_models import OrderDB
    with SessionLocal() as db:
        db.add(OrderDB(order_id=uuid.uuid4().hex[:8], customer_po_number=f"MGN-{_W}", sales_order_number=f"SO-MGN-{_W}", customer_id="c9", customer_name="Margin Co",
                       status="RECEIVED", total_revenue=1000, total_expense=640, gross_margin_pct=36, line_items=[]))
        db.commit()
    boss = platform_tools.order_detail({"search": f"MGN-{_W}"}, BOSS)
    assert "margin 36" in boss and "cost 640" in boss
    for who in (OP, VIEWER):
        out = platform_tools.order_detail({"search": f"MGN-{_W}"}, who)
        assert "640" not in out and "36" not in out.replace(_W, "") and "for managers" in out


def test_operator_asking_about_money_in_chat_gets_a_plain_no_with_no_number(monkeypatch):
    from app.config import settings
    from tests.test_adversary_copilot import ScriptedAI, _call
    fake = ScriptedAI([_call("order_detail", search=f"MGN-{_W}"), {"content": "I can't show costs or margins to your role; a manager can.", "tool_calls": []}])
    monkeypatch.setattr(agent, "get_provider", lambda: fake)
    monkeypatch.setattr(settings, "ASSISTANT_ENABLED", True)
    test_order_margin_is_answered_for_a_manager_and_declined_in_words_for_an_operator()
    out = agent.chat([{"role": "user", "content": "What is the margin on the Margin Co order?"}], OP)
    assert "640" not in str(fake.seen) and "can't show" in out["reply"]
