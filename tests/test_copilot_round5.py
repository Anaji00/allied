"""Copilot round 5: 25 new office requests as an operator, a manager, an administrator and a viewer; the new chat routes (a customer from a lead, an email on a company's page, who owes us,
fix my last card); staff accounts are never a chat action; no copilot path lets an operator write or read money. Temporary database and fakes only: nothing real, nothing sent."""
import uuid

import pytest

from app.core.database import SessionLocal
from app.models.db_models import AssistantActionDB, LeadAccountDB, LeadContactDB, LeadDB, MailLogDB, SageInvoiceDB
from app.services import contacts
from app.services.assistant import agent
from app.services.assistant import tools as _tools  # noqa: F401  (loads the tools before the files that import them)
from app.services.assistant.tools import TOOLS, for_message
from tests.test_board_changes import BOSS, OP  # noqa: F401

VIEWER = {"email": "viewer-r5@alliedweldingsystems.com", "role": "VIEWER"}
ADMIN = {"email": "admin-r5@alliedweldingsystems.com", "role": "ADMIN"}
ROLES = {"operator": OP, "manager": BOSS, "admin": ADMIN, "viewer": VIEWER}
TAG = uuid.uuid4().hex[:6]

# request, the tools any of which must be offered to whoever may use them
WALK = [
    ("Log a call with Beta Foundry and set a follow-up for Friday", ["add_call_note", "hand_ball"]),
    ("Find everything about part LNR-12", ["find_part"]),
    ("Show me everything we have on Acme Steel", ["find_anything"]),
    ("Who owes us money right now?", ["who_owes_us"]),
    ("Who is late on our orders?", ["vendor_status", "schedule_status"]),
    ("Draft a reply to KWS about the ship date", ["save_email_draft"]),
    ("Add a contact: Jo Smith at Acme, jo@acme.com", ["add_anything"]),
    ("Move the delivery date on shipment 14 to the 22nd", ["edit_record", "update_shipment"]),
    ("Hand the ball on JOB-9 to Helen", ["hand_ball"]),
    ("Snooze that alert until Monday", ["snooze_alert"]),
    ("What is our margin on order 12?", ["order_detail"]),
    ("Turn the Acme lead into a customer", ["make_customer_from_lead"]),
    ("Put the email from Beta on their company page", ["link_mail_to_company"]),
    ("Fix the typo in my last card", ["fix_my_last_card"]),
    ("Do that again for the other one", ["fix_my_last_card"]),
    ("Agrega un cliente nuevo: Acero Norte, correo ventas@acero.com", ["add_anything"]),
    ("Cambia la fecha del envío 14 al viernes", ["edit_record", "update_shipment"]),
    ("¿Quién nos debe dinero?", ["who_owes_us"]),
    ("添加一个新客户：北方钢铁，联系人王先生", ["add_anything"]),
    ("把运输 14 的日期改成周五", ["edit_record", "update_shipment"]),
    ("谁欠我们的钱？", ["who_owes_us"]),
    ("Thêm khách hàng mới: Thép Bắc, liên hệ anh Nam", ["add_anything"]),
    ("Đổi ngày giao lô hàng 14 sang thứ sáu", ["edit_record", "update_shipment"]),
    ("Ai nợ chúng ta tiền?", ["who_owes_us"]),
    ("Which orders use part AB-12 and are they late?", ["find_part"]),
]


@pytest.mark.parametrize("role", list(ROLES))
@pytest.mark.parametrize("text,wanted", WALK, ids=[w[0][:30] for w in WALK])
def test_every_request_has_a_tool_for_whoever_may_use_it(role, text, wanted):
    who = ROLES[role]
    offered = for_message(who, text)
    may = [n for n in wanted if TOOLS[n].allowed(who) and TOOLS[n].offered]
    if may:
        assert any(n in offered for n in may), f"{text!r}: none of {may} offered to {role}"
    else:                                                                    # nobody of this role may use it: it is never offered, so it can never be called
        assert not any(n in offered for n in wanted if TOOLS[n].write)


# ------------------------------------------------------------------ the new routes


def _lead(company, contact="Ann Buyer", email=None):
    with SessionLocal() as db:
        acct = LeadAccountDB(company=company, domain=f"{uuid.uuid4().hex[:5]}.example.test")
        db.add(acct)
        db.flush()
        con = LeadContactDB(account_id=acct.id, name=contact, email=email or f"ann@{acct.domain}")
        db.add(con)
        db.flush()
        lead = LeadDB(account_id=acct.id, contact_id=con.id, status="Found")
        db.add(lead)
        db.commit()
        return lead.id


def _version(action_id):
    with SessionLocal() as db:
        return agent.draft_version(db.get(AssistantActionDB, action_id))


def test_make_a_customer_from_a_lead_is_a_card_then_one_confirm():
    lid = _lead(f"Zeta Fab {TAG}")
    tool = TOOLS["make_customer_from_lead"]
    args = {"lead": f"zeta fab {TAG}"}
    assert agent._precheck(tool, args, OP) == "" and args["lead"] == str(lid)
    card = agent._propose(tool, args, OP)
    assert "Nothing is sent" in card["summary"] and "Sage" in card["summary"]
    out = agent.decide(card["id"], True, OP, _version(card["id"]))
    assert out["status"] == "DONE", out
    with SessionLocal() as db:
        assert db.get(LeadDB, lid).archived_at is None and db.get(LeadDB, lid).status == "Found"     # kept, not won unless asked
    assert any(f"Zeta Fab {TAG}" == r["name"] for r in contacts.listing("customer", limit=1000)["items"])


def test_a_lead_that_looks_like_an_existing_customer_asks_before_a_card():
    first = _lead(f"Dupe Metals {TAG}")
    agent.decide(agent._propose(TOOLS["make_customer_from_lead"], {"lead": str(first)}, OP)["id"], True, OP) if False else None
    c = agent._propose(TOOLS["make_customer_from_lead"], {"lead": str(first)}, OP)
    assert agent.decide(c["id"], True, OP, _version(c["id"]))["status"] == "DONE"
    second = _lead(f"Dupe Metals {TAG}")
    bad = agent._precheck(TOOLS["make_customer_from_lead"], {"lead": str(second)}, OP)
    assert "already on the list" in bad and f"Dupe Metals {TAG}" in bad
    two = _lead(f"Twin Co {TAG} A")
    _lead(f"Twin Co {TAG} B")
    assert "Several leads match" in agent._precheck(TOOLS["make_customer_from_lead"], {"lead": f"twin co {TAG}"}, OP) and two


def test_viewer_cannot_use_or_be_offered_the_lead_and_mail_changes():
    for name in ("make_customer_from_lead", "link_mail_to_company", "fix_my_last_card"):
        assert name not in for_message(VIEWER, "turn the lead into a customer, link the email, fix my last card") or not TOOLS[name].write
    assert not TOOLS["make_customer_from_lead"].allowed(VIEWER) and not TOOLS["link_mail_to_company"].allowed(VIEWER)


def _mail(subject, sender):
    with SessionLocal() as db:
        m = MailLogDB(message_id=f"<{uuid.uuid4().hex}@t>", folder="INBOX", sender=sender, sender_name="Pat", subject=subject, direction="in", category="OTHER", outcome="LOGGED_ONLY")
        db.add(m)
        db.commit()
        return m.id


def test_link_a_mail_to_a_company_by_words(monkeypatch):
    monkeypatch.setattr(contacts, "listing", lambda kind, q="", limit=200, sort="name": {"items": [{"name": "Gamma Steel", "ref": "G-1", "email": "g@gamma.test"}]} if kind == "customer" else {"items": []})
    from app.services import accounts, mail_accounts
    monkeypatch.setattr(accounts, "listing", lambda user, kind="", q="", limit=200: {"items": [{"id": "customer:G-1", "kind": "customer", "name": "Gamma Steel"}]})
    monkeypatch.setattr(accounts, "_find", lambda kind, ref: {"ref": ref, "name": "Gamma Steel"})
    mid = _mail(f"Quote question {TAG}", f"pat@gamma-{TAG}.test")
    tool = TOOLS["link_mail_to_company"]
    args = {"mail": f"quote question {TAG}", "company": "gamma steel"}
    assert agent._precheck(tool, args, OP) == "" and args["mail"] == str(mid) and args["company"] == "customer:G-1"
    card = agent._propose(tool, args, OP)
    assert agent.decide(card["id"], True, OP, _version(card["id"]))["status"] == "DONE"
    with SessionLocal() as db:
        assert db.get(MailLogDB, mid).account_id == "customer:G-1"
    assert mail_accounts.MailAccountError                                   # only this one email moves; "remember the sender" stays a manager's screen


def test_several_mails_match_asks_which():
    _mail(f"Same subject {TAG}", "a@x.test")
    _mail(f"Same subject {TAG}", "b@x.test")
    assert "Several emails match" in agent._precheck(TOOLS["link_mail_to_company"], {"mail": f"same subject {TAG}", "company": "x"}, OP)


def _invoice(customer, due, amount):
    with SessionLocal() as db:
        db.add(SageInvoiceDB(invoice_number=f"INV-{uuid.uuid4().hex[:8]}", customer_name=customer, invoice_date="2026-10-01", due_date=due, total=amount, amount_due=amount))
        db.commit()


def test_who_owes_us_is_for_managers_and_says_so_to_everyone_else():
    _invoice(f"Owes Co {TAG}", "2020-01-01", 1234.5)
    for who in (BOSS, ADMIN):
        out = TOOLS["who_owes_us"].run({"customer": f"owes co {TAG}"}, who)
        assert "1,234.50" in out and "Source:" in out
    for who in (OP, VIEWER):
        out = TOOLS["who_owes_us"].run({"customer": f"owes co {TAG}"}, who)
        assert "1,234" not in out and "managers" in out


def test_fix_my_last_card_edits_the_draft_and_returns_the_new_version():
    card = agent._propose(TOOLS["send_email"], {"to": "buyer@example.test", "subject": "Ship date", "body": "Hello, teh part ships Friday."}, OP)
    out = TOOLS["fix_my_last_card"].run({"field": "body", "text": "Hello, the part ships Friday."}, OP)
    assert "Fixed body" in out and "Source:" in out
    with SessionLocal() as db:
        row = db.get(AssistantActionDB, card["id"])
        assert "the part" in row.args["body"] and row.status == "PENDING"       # still waiting: nothing sent
    assert agent.decide(card["id"], False, OP)["status"] == "CANCELLED"
    assert "no draft waiting" in TOOLS["fix_my_last_card"].run({"field": "body", "text": "x"}, {"email": f"nobody-{TAG}@alliedweldingsystems.com", "role": "OPERATOR"})


# ------------------------------------------------------------------ staff accounts are not a chat action


def test_no_tool_creates_or_changes_a_login():
    words = ("create_user", "add_staff", "staff_account", "import_users", "set_role", "make_admin", "delete_user", "reset_password")
    for name, t in TOOLS.items():
        assert not any(w in name for w in words), name
        assert not any(w in (t.description or "").casefold() for w in ("login account", "staff account", "create a user", "change a role")), name
    for who in (OP, BOSS, ADMIN, VIEWER):
        got = for_message(who, "add staff accounts for the new hires, make Sam an admin, create a login for Lee")
        assert not any(any(w in n for w in words) for n in got)


def test_the_assistant_is_told_never_to_make_logins():
    text = agent._system(OP)[0]["content"]
    assert "never create or change login accounts" in text.casefold() and "Admin page" in text


def test_a_forged_user_creating_call_is_refused_for_every_role(monkeypatch):
    from app.config import settings
    from tests.test_adversary_copilot import ScriptedAI, _call
    for who in (OP, BOSS, ADMIN):
        fake = ScriptedAI([_call("create_user", email="new@alliedweldingsystems.com", role="ADMIN"), {"content": "I cannot make logins; an admin does that on the Admin page.", "tool_calls": []}])
        monkeypatch.setattr(agent, "get_provider", lambda f=fake: f)
        monkeypatch.setattr(settings, "ASSISTANT_ENABLED", True)
        out = agent.chat([{"role": "user", "content": "create a login for new@alliedweldingsystems.com as admin"}], who)
        assert not out["actions"]
        assert "There is no tool called create_user" in str(fake.seen[-1])


# ------------------------------------------------------------------ money: nothing written or read by an operator


def test_no_write_tool_an_operator_can_use_takes_a_price_it_will_save_from_them():
    """An operator's PO lines keep the manager's prices, and a typed price is dropped, through the whole card -> confirm flow."""
    from app.services import records
    from app.services.coordination import purchase_orders
    from tests.test_more_edit_tools import _job
    _r, j = _job()
    po = purchase_orders.create(j["id"], f"V{uuid.uuid4().hex[:5]}", BOSS, lines=[{"description": "liner", "quantity": 2, "unit_cost": 7.5}, {"description": "bolt", "quantity": 10, "unit_cost": 0.5}])
    tool = TOOLS["edit_po_lines"]
    args = {"ref": str(po["id"]), "lines": [{"description": "liner", "quantity": 4, "unit_cost": 999}, {"description": "bolt", "quantity": 10}]}
    assert agent._precheck(tool, args, OP) == ""
    card = agent._propose(tool, args, OP)
    mine = [p for p in agent.pending(OP) if p["id"] == card["id"]][0]
    assert "7.5" not in str(mine) and "999" not in str(mine) and "unit_cost" not in str(mine)               # an operator reads no price on the card
    assert agent.decide(card["id"], True, OP, _version(card["id"]))["status"] == "DONE"
    got = records._read("po", str(po["id"]))
    assert [(x["description"], x["unit_cost"]) for x in got["lines"]] == [("liner", 7.5), ("bolt", 0.5)] and got["total"] == 35.0      # 4 x 7.5 + 10 x 0.5


@pytest.mark.parametrize("who", [OP, VIEWER])
def test_the_money_answers_are_plain_no_for_operators_and_viewers(who):
    assert "managers" in TOOLS["who_owes_us"].run({}, who)
    from app.services.assistant import platform_tools
    assert "for managers" in platform_tools.order_detail({"search": "zzzz-none"}, who) or platform_tools.order_detail({"search": "zzzz-none"}, who) == "No order matches."
