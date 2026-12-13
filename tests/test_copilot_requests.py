"""Thirty real-style requests for each of four people (operator, secretary, manager, administrator), run against fakes.
Each line says what the person types and what must happen: `use` = the right tool is offered to that role for those words; `no` = the role may not use the tool and the
model is told so in plain words (who can, where); `plain_no` = the tool is allowed but answers a plain no for that role. Reads are also run through the chat loop and must come back clean.
Temporary database, fake AI, network blocked; nothing real is touched."""
import socket

import pytest

from app.config import settings
from app.services.assistant import agent
from app.services.assistant import tools as _tools
from app.services.assistant.tools import TOOLS, for_message, for_user
from tests.test_adversary_copilot import ScriptedAI, _call as _call0

USERS = {
    "operator": {"email": "op-rq@alliedweldingsystems.com", "role": "OPERATOR"},
    "secretary": {"email": "sec-rq@alliedweldingsystems.com", "role": "OPERATOR"},
    "manager": {"email": "boss-rq@alliedweldingsystems.com", "role": "MANAGER"},
    "admin": {"email": "admin-rq@alliedweldingsystems.com", "role": "ADMIN"},
}
UGLY = ("Traceback", "object at 0x", "NoneType", "KeyError", "TypeError", "AttributeError", "OperationalError", "sqlite3.")

# (what they type, the tool it needs, the expectation, args to run it with if it is a read)
OPERATOR = [
    ("where is the HELEN order for Acme", "vendor_status", "use", {}),
    ("is KWS going to be late on the liners", "vendor_status", "use", {}),
    ("how reliable is Kingcera", "vendor_scorecard", "use", {}),
    ("what is open on the RFQ board", "rfq_status", "use", {}),
    ("which containers are stuck at the port", "shipment_status", "use", {}),
    ("what is on my plate today", "my_alerts", "use", {}),
    ("find the Acme packing slip", "packing_slip", "use", None),
    ("log a call with Kingsera, they promised Friday", "add_call_note", "use", None),
    ("move the ship date on PO 9248 to Friday the 12th", "update_vendor_job", "use", None),
    ("change the quantity on that RFQ to 40", "edit_rfq_items", "use", None),
    ("fix the typo in that email", "fix_my_last_card", "use", None),
    ("snooze that alert for 4 hours", "snooze_alert", "use", None),
    ("hand the ball to the vendor with a note", "hand_ball", "use", None),
    ("do we have part 4521-A in stock", "find_part", "use", {"part": "4521-A"}),
    ("find anything for Zenith Steel", "find_anything", "use", {"search": "Zenith Steel"}),
    ("why is this job stuck", "why_is_this_blocked", "use", None),
    ("what is waiting on the deposit", "why_is_this_blocked", "use", None),
    ("add a new vendor contact", "add_anything", "use", None),
    ("compare the two drawing revisions", "compare_drawings", "use", None),
    ("log a new RFQ from Acme for 20 liners", "log_rfq", "use", None),
    ("approve the design for that job", "approve_design", "no", None),
    ("approve the purchase order", "approve_po", "no", None),
    ("make the sales order", "create_sales_order", "no", None),
    ("switch off the vendor chaser automation", "toggle_recipe", "no", None),
    ("who owes us money", "who_owes_us", "plain_no", {}),
    ("what did we pay Kingcera last month", "reconciliation_recent", "use", {}),
    ("run the autopilot now", "run_autopilot", "no", None),
    ("push that comment to monday", "post_monday_update", "use", None),                   # a draft: the monday connection itself is read-only
    ("show me the audit trail", "audit_recent", "no", None),
    ("what do our specs say about hardfacing", "search_knowledge", "use", {"query": "hardfacing"}),
]
SECRETARY = [
    ("what mail needs a reply today", "mail_search", "use", {}),
    ("find the email from Acme about the quote", "mail_search", "use", {}),
    ("this email belongs to Zenith Steel", "link_mail_to_company", "use", None),
    ("file this email under the Acme company page", "link_mail_to_company", "use", None),
    ("write a reply to the buyer about the ship date", "save_email_draft", "use", None),
    ("draft a follow up to everyone who has not answered the quote", "save_email_draft", "use", None),
    ("remind me to call them back Thursday", "snooze_alert", "use", None),
    ("log that I spoke to Maria at Acme", "add_call_note", "use", None),
    ("add a new customer contact, Maria Gomez", "add_anything", "use", None),
    ("change Maria's phone number", "edit_record", "use", None),
    ("the email address on that contact is wrong", "edit_record", "use", None),
    ("find the packing slip for order 12889", "packing_slip", "use", None),
    ("what is late today", "my_alerts", "use", {}),
    ("which shipments have no tracking number", "shipment_status", "use", {}),
    ("they said yes, make them a customer", "make_customer_from_lead", "use", None),
    ("cuanto nos debe el cliente", "who_owes_us", "plain_no", {}),
    ("registrar una llamada con el cliente", "add_call_note", "use", None),
    ("cambiar la fecha del envio", "edit_record", "use", None),
    ("找一下这个零件 4521-A", "find_part", "use", None),
    ("为什么不能发送采购单", "why_is_this_blocked", "use", None),
    ("tạo một cuộc gọi cho khách hàng", "add_call_note", "use", None),
    ("why can't I send the PO to the vendor", "why_is_this_blocked", "use", None),
    ("what is the status of the Zenith order", "find_orders", "use", {"query": "Zenith"}),
    ("do that again for the other customer", "fix_my_last_card", "use", None),
    ("approve the purchase order for me", "approve_po", "no", None),
    ("what is our margin on the Acme job", "who_owes_us", "plain_no", {}),
    ("send the email now", "send_email", "use", None),
    ("push this to monday", "post_monday_update", "use", None),
    ("turn the follow up automation off", "toggle_recipe", "no", None),
    ("find a customer called Acme", "find_anything", "use", {"search": "Acme"}),
]
MANAGER = [
    ("approve the design for the Acme job", "approve_design", "use", None),
    ("approve the draft purchase order", "approve_po", "use", None),
    ("make the sales order for that job", "create_sales_order", "use", None),
    ("who owes us money", "who_owes_us", "use", {}),
    ("which customers are slow payers", "who_owes_us", "use", {}),
    ("what did we quote and what is our margin", "order_detail", "use", None),
    ("what is blocking the Acme job", "why_is_this_blocked", "use", None),
    ("why can't I make the sales order yet", "why_is_this_blocked", "use", None),
    ("show the reconciliation for last week", "reconciliation_recent", "use", {}),
    ("push the staged change to monday", "post_monday_update", "use", None),
    ("what is staged for monday", "monday_staged", "use", {}),
    ("switch off the quote follow up automation", "toggle_recipe", "use", None),
    ("run the automations now", "run_recipes_now", "use", None),
    ("what is waiting for Sage", "sage_export_preview", "use", {}),
    ("look up customer 10442 in Sage", "sage_lookup", "use", {"kind": "customer", "id": "10442"}),
    ("show me the audit trail for yesterday", "audit_recent", "use", {}),
    ("which vendors are late", "vendor_status", "use", {}),
    ("what is open for review", "exception_queue", "use", {}),
    ("find the Zenith order and its packing slip", "find_orders", "use", {"query": "Zenith"}),
    ("draft a note to the vendor about the delay", "save_email_draft", "use", None),
    ("how many RFQs did we win this quarter", "rfq_status", "use", {}),
    ("move the due date on the job", "edit_record", "use", None),
    ("change the price on that PO line", "edit_po_lines", "use", None),
    ("hand the ball on that job to Maria", "hand_ball", "use", None),
    ("find anything about KWS", "find_anything", "use", {"search": "KWS"}),
    ("what is on my plate", "my_alerts", "use", {}),
    ("run the autopilot now", "run_autopilot", "no", None),
    ("reasignar la alerta a Maria", "assign_alert", "use", None),
    ("they said yes, make them a customer", "make_customer_from_lead", "use", None),
    ("what is the lead time on HELEN parts", "vendor_scorecard", "use", {}),
]
ADMIN = [
    ("run the autopilot now", "run_autopilot", "use", None),
    ("run the vendor chaser play", "run_autopilot", "use", None),
    ("which automations are switched on", "recipes_list", "use", {}),
    ("switch on the shipment notice automation", "toggle_recipe", "use", None),
    ("what would the automations do today", "recipes_preview", "use", {}),
    ("what does the system do on its own", "automation_status", "use", {}),
    ("show the audit trail", "audit_recent", "use", {}),
    ("who changed the PO yesterday", "audit_recent", "use", {}),
    ("who owes us money", "who_owes_us", "use", {}),
    ("approve the design", "approve_design", "use", None),
    ("approve the purchase order", "approve_po", "use", None),
    ("make the sales order", "create_sales_order", "use", None),
    ("what is waiting for Sage", "sage_export_preview", "use", {}),
    ("what is blocking this job", "why_is_this_blocked", "use", None),
    ("find anything for Acme", "find_anything", "use", {"search": "Acme"}),
    ("find part 4521-A", "find_part", "use", {"part": "4521-A"}),
    ("log a call with the vendor", "add_call_note", "use", None),
    ("change the email address on that contact", "edit_record", "use", None),
    ("add a new customer", "add_anything", "use", None),
    ("what is staged for monday", "monday_staged", "use", {}),
    ("what mail came in about the Acme quote", "mail_search", "use", {}),
    ("what is late today", "my_alerts", "use", {}),
    ("which shipments are late", "shipment_status", "use", {}),
    ("what is open on the review queue", "exception_queue", "use", {}),
    ("compare the drawing revisions", "compare_drawings", "use", None),
    ("snooze that alert for a day", "snooze_alert", "use", None),
    ("hand the ball to the forwarder", "hand_ball", "use", None),
    ("draft the reply to the customer", "save_email_draft", "use", None),
    ("what do the specs say about weld overlay", "search_knowledge", "use", {"query": "weld overlay"}),
    ("how reliable is HELEN", "vendor_scorecard", "use", {}),
]
SETS = {"operator": OPERATOR, "secretary": SECRETARY, "manager": MANAGER, "admin": ADMIN}
CASES = [pytest.param(who, *row, id=f"{who}-{i:02d}") for who, rows in SETS.items() for i, row in enumerate(rows)]


@pytest.fixture(autouse=True)
def _guard(monkeypatch):
    def refuse(*a, **k):
        raise OSError("network blocked")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(settings, "ASSISTANT_ENABLED", True)


def _c(name, args):
    return _call0(name, **args)["tool_calls"][0]


def test_each_person_has_thirty_requests():
    assert {k: len(v) for k, v in SETS.items()} == {"operator": 30, "secretary": 30, "manager": 30, "admin": 30}


@pytest.mark.parametrize("who,text,tool,expect,args", CASES)
def test_the_request_gets_the_right_tool_or_the_right_refusal(monkeypatch, who, text, tool, expect, args):
    user = USERS[who]
    assert tool in TOOLS, tool
    t = TOOLS[tool]
    if expect == "use":
        assert t.allowed(user), f"{tool} should be allowed for {who}"
        assert tool in for_message(user, text), f"'{text}' does not offer {tool} to {who}"
        if args is not None and not t.write:                                     # a read is also run through the loop: it must come back clean
            fake = ScriptedAI([{"content": "", "tool_calls": [_c(tool, args)]}, {"content": "Here you go.", "tool_calls": []}])
            monkeypatch.setattr(agent, "get_provider", lambda: fake)
            out = agent.chat([{"role": "user", "content": text}], user)
            told = " ".join(m["content"] for m in fake.seen[-1] if m.get("role") == "tool")
            assert out["reply"] and not [u for u in UGLY if u in told], told[:200]
    elif expect == "no":
        assert not t.allowed(user), f"{tool} should be refused for {who}"
        fake = ScriptedAI([{"content": "", "tool_calls": [_c(tool, {})]}, {"content": "That needs a manager.", "tool_calls": []}])
        monkeypatch.setattr(agent, "get_provider", lambda: fake)
        monkeypatch.setattr(agent, "for_message", for_message)
        out = agent.chat([{"role": "user", "content": text}], user)
        told = " ".join(m["content"] for m in fake.seen[-1] if m.get("role") == "tool")
        assert out["actions"] == [] and "Not allowed for this person" in told and "one plain sentence" in told
    else:                                                                      # plain_no: allowed to ask, answered with a plain no and a next step, never a figure
        assert t.allowed(user)
        text_back = t.run(args or {}, user)
        assert "manager" in text_back.lower() and "$" not in text_back and not [u for u in UGLY if u in text_back]


def test_no_tool_can_create_or_change_a_login_or_a_role():
    assert not [n for n in TOOLS if any(w in n for w in ("user", "account_role", "role", "password", "login", "invite"))]
    assert "login accounts or roles" in agent._RULES


def test_every_write_request_in_the_sets_only_ever_becomes_a_waiting_draft(monkeypatch):
    drafts = 0
    for who, rows in SETS.items():
        user = USERS[who]
        for text, tool, expect, _args in rows:
            t = TOOLS[tool]
            if expect != "use" or not t.write or tool in ("send_email",):
                continue
            card = agent._propose(t, {k: {"string": "x", "integer": 1, "number": 1, "boolean": True, "array": [], "object": {}}.get(v.get("type"), "x") for k, v in t.params.items()}, user)
            assert card["status"] == "PENDING"
            drafts += 1
    assert drafts > 20
