"""Three more everyday things in chat. Two are changes the person confirms on a card: make a customer from a lead (nothing is sent, nothing goes to Sage or monday, the lead is kept) and
say which company an email belongs to. One is a read: who owes us money, which is for managers only. Staff logins are NOT here: an admin makes those on the Admin page, never through chat."""

from typing import Any, Dict, List

from app.services.assistant.tools import Tool, _s, add_card


def _lead_id(words: Any) -> int:
    """The one open lead these words name (an id, a company or a contact); several are asked about, never guessed."""
    from sqlalchemy import or_

    from app.core.database import SessionLocal
    from app.models.db_models import LeadAccountDB, LeadContactDB, LeadDB

    text = " ".join(str(words or "").split())[:100]
    if not text:
        raise ValueError("Say which lead (its number, or the company or contact).")
    with SessionLocal() as db:
        if text.lstrip("#").isdigit():
            row = db.get(LeadDB, int(text.lstrip("#")))
            if row is None or row.archived_at is not None:
                raise LookupError(f"There is no lead {text}.")
            return row.id
        like = f"%{text}%"
        rows = (db.query(LeadDB, LeadAccountDB, LeadContactDB).outerjoin(LeadAccountDB, LeadAccountDB.id == LeadDB.account_id)
                .outerjoin(LeadContactDB, LeadContactDB.id == LeadDB.contact_id)
                .filter(LeadDB.archived_at.is_(None), or_(LeadAccountDB.company.ilike(like), LeadContactDB.name.ilike(like), LeadContactDB.email.ilike(like)))
                .order_by(LeadDB.id.desc()).limit(6).all())
    if not rows:
        raise LookupError(f"No lead matches '{text}'.")
    if len(rows) > 1:
        raise ValueError("Several leads match: " + "; ".join(f"#{l.id} {(a.company if a else '') or 'no company'}" + (f" ({c.name})" if c else "") for l, a, c in rows[:5]) + ". Ask the user which.")
    return rows[0][0].id


def _customer_account(words: Any) -> str:
    from app.services import accounts, contacts

    text = " ".join(str(words or "").split())
    items = contacts.listing("customer", q=text, limit=6)["items"]
    exact = [r for r in items if accounts._canon_key(r["name"]) == accounts._canon_key(text)]
    items = exact or items
    if not items:
        raise LookupError(f"No customer matches '{text}'.")
    if len(items) > 1:
        raise ValueError("Several customers match: " + ", ".join(r["name"] for r in items[:5]) + ". Ask the user which.")
    return accounts.account_id("customer", items[0]["ref"])


def _lead_company(lead_id: int) -> Dict[str, Any]:
    from app.core.database import SessionLocal
    from app.models.db_models import LeadAccountDB, LeadContactDB, LeadDB

    with SessionLocal() as db:
        lead = db.get(LeadDB, lead_id)
        acct = db.get(LeadAccountDB, lead.account_id) if lead and lead.account_id else None
        contact = db.get(LeadContactDB, lead.contact_id) if lead and lead.contact_id else None
        return {"company": (acct.company if acct else "") or "", "domain": (acct.domain if acct else "") or "", "contact": contact.name if contact else "", "email": (contact.email if contact else "") or ""}


def _check_lead(a: Dict[str, Any], user: Dict[str, Any]) -> None:
    from app.services import lead_customers

    a["lead"] = str(_lead_id(a.get("lead")))
    info = _lead_company(int(a["lead"]))
    if not info["company"].strip():
        raise ValueError("That lead has no company name, so a customer cannot be made from it.")
    a["_company"] = info["company"]
    if str(a.get("account") or "").strip():
        a["account"] = _customer_account(a["account"])
        return
    a.pop("account", None)
    domains = [d for d in {lead_customers._domain(info["email"]), str(info["domain"]).strip().lower()} if d]
    same = lead_customers._candidates(info["company"], domains)
    if same:
        raise ValueError(f"{info['company']} looks like a customer already on the list: {', '.join(c['name'] for c in same[:3])}. Ask the user whether to link the lead to one of them (give `account`).")


def make_customer_from_lead(args: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import lead_customers

    body: Dict[str, Any] = {"mark_won": bool(args.get("mark_won"))}
    if args.get("account"):
        body["account_id"] = str(args["account"])
    try:
        out = lead_customers.make_customer(int(args["lead"]), body, user)
    except lead_customers.MakeCustomerError as exc:
        raise ValueError(exc.message) from exc
    name = (out.get("account") or {}).get("name") or args.get("_company") or "the customer"
    return {"done": f"{'Customer ' + name + ' made' if out.get('created') else 'Lead linked to ' + name}. The lead is kept. Next: open the customer to add its contacts.",
            "link": (out.get("account") or {}).get("link")}


def _mail_id(words: Any) -> int:
    from app.core.database import SessionLocal
    from app.models.db_models import MailLogDB

    text = " ".join(str(words or "").split())[:120]
    if not text:
        raise ValueError("Say which email (its number, or a few words of the subject or sender).")
    with SessionLocal() as db:
        if text.lstrip("#").isdigit():
            row = db.get(MailLogDB, int(text.lstrip("#")))
            if row is None:
                raise LookupError(f"There is no email {text}.")
            return row.id
        like = f"%{text}%"
        rows = db.query(MailLogDB).filter(MailLogDB.direction != "out", (MailLogDB.subject.ilike(like)) | (MailLogDB.sender.ilike(like)) | (MailLogDB.sender_name.ilike(like))
                                          ).order_by(MailLogDB.received_at.desc()).limit(6).all()
        if not rows:
            raise LookupError(f"No email matches '{text}'.")
        if len(rows) > 1:
            raise ValueError("Several emails match: " + "; ".join(f"#{r.id} {r.subject[:50]} (from {r.sender})" for r in rows[:5]) + ". Ask the user which.")
        return rows[0].id


def _company_account(words: Any) -> str:
    from app.services import accounts

    text = " ".join(str(words or "").split())
    if not text:
        raise ValueError("Say which company.")
    items = accounts.listing({"role": "ADMIN"}, q=text, limit=8)["items"]
    items = [r for r in items if r["kind"] in ("customer", "vendor")]
    exact = [r for r in items if accounts._canon_key(r["name"]) == accounts._canon_key(text)]
    items = exact or items
    if not items:
        raise LookupError(f"No customer or vendor matches '{text}'.")
    if len(items) > 1:
        raise ValueError("Several companies match: " + ", ".join(f"{r['name']} ({r['kind']})" for r in items[:5]) + ". Ask the user which.")
    return items[0]["id"]


def _check_mail(a: Dict[str, Any], user: Dict[str, Any]) -> None:
    a["mail"] = str(_mail_id(a.get("mail")))
    a["company"] = _company_account(a.get("company"))


def link_mail_to_company(args: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import mail_accounts

    try:
        out = mail_accounts.link(int(args["mail"]), str(args["company"]), False, user)
    except mail_accounts.MailAccountError as exc:
        raise ValueError(str(exc)) from exc
    return {"done": f"Email {args['mail']} is now on {(out.get('account') or {}).get('name') or 'that company'}'s page. Only this email: future mail from the sender is not moved."}


def _summary_lead(a: Dict[str, Any]) -> str:
    head = (f"Make a customer from lead {a.get('lead')} ({a.get('_company') or 'its company'})" if not a.get("account")
            else f"Link lead {a.get('lead')} ({a.get('_company') or ''}) to customer {a.get('account')}")
    return head + ("; mark the lead Won" if a.get("mark_won") else "") + "\nNothing is sent. Nothing goes to Sage or monday. The lead is kept."


def who_owes_us(args: Dict[str, Any], user: Dict[str, Any]) -> str:
    """Open customer invoices from the last Sage import, biggest first. Money, so managers and administrators only."""
    from app.core.database import SessionLocal
    from app.core.money_view import sees_order_money
    from app.models.db_models import SageInvoiceDB
    from app.services.coordination import workdays

    if not sees_order_money(user):
        return "Open balances are for managers and administrators. A manager can look it up. Next step: ask a manager, or ask me about a job or order's status instead."
    term = " ".join(str(args.get("customer") or "").split()).casefold()
    today = workdays.now().date().isoformat()
    with SessionLocal() as db:
        rows = [r for r in db.query(SageInvoiceDB).filter(SageInvoiceDB.amount_due.isnot(None), SageInvoiceDB.amount_due > 0).all() if not term or term in str(r.customer_name or "").casefold()]
    if not rows:
        return "Nothing is open in the last Sage import" + (f" for '{term}'" if term else "") + ". Source: the last Sage invoice import."
    by: Dict[str, List[Any]] = {}
    for r in rows:
        by.setdefault(r.customer_name or r.customer_id or "?", []).append(r)
    lines = []
    for name, inv in sorted(by.items(), key=lambda kv: -sum(float(i.amount_due) for i in kv[1]))[:10]:
        late = sum(float(i.amount_due) for i in inv if i.due_date and i.due_date < today)
        lines.append(f"- {name}: {sum(float(i.amount_due) for i in inv):,.2f} open, {late:,.2f} late ({len(inv)} invoice(s))")
    add_card("record", "Open invoices", f"{len(rows)} invoice(s), {len(by)} customer(s)", [{"label": "Open", "action": "open", "href": "/inbox?list=money"}])
    return "\n".join(lines) + "\nSource: the last Sage invoice import. Next: open Money on Today to chase one."


_TEXT_FIELDS = {"body", "subject", "text", "note", "message", "description", "title", "summary", "greeting", "signature"}


def fix_my_last_card(args: Dict[str, Any], user: Dict[str, Any]) -> str:
    """Change one field of the person's own waiting draft (the newest unless an id is given), for 'fix the typo in my last card'. Nothing is run or sent: the draft stays waiting, and
    the card that comes back carries the new version, so the confirm sends exactly this text."""
    from app.services.assistant import agent

    mine = [d for d in agent.pending(user) if d.get("from") == "assistant"]          # the person's own cards: never a system (autopilot) draft that only shows up for reviewers
    if not mine:
        return "You have no draft waiting, so there is nothing to fix. Next: ask me for the change again."
    want = str(args.get("action") or "").strip()
    row = next((p for p in mine if p["id"] == want), None) if want else mine[0]
    if row is None:
        return "That draft is not waiting any more. Say which one to fix."
    field, text = str(args.get("field") or "").strip(), args.get("text")
    if field and field.casefold() not in _TEXT_FIELDS:                       # words only: who it goes to, an address, a number or an amount is changed on the draft's own edit screen
        return (f"I do not change '{field[:30]}' from chat. Open the draft and change it on its edit screen, where you see the old and the new value. "
                f"I can fix the wording: {', '.join(sorted(_TEXT_FIELDS))}.")
    if not field or text in (None, ""):
        shown = ", ".join(k for k in (row.get("args") or {}) if not str(k).startswith("_"))[:200]
        return f"Say which part to change and the new text. The draft has: {shown}."
    try:
        out = agent.edit_action(row["id"], {field: str(text)}, user)
    except (ValueError, LookupError, PermissionError) as exc:
        return f"Not changed: {exc}"
    add_card("draft", out["summary"].split(chr(10))[0][:80], "Fixed. Check it, then confirm.",
             [{"label": "Edit & Send Draft", "action": "edit", "action_id": out["id"]}, {"label": "Cancel", "action": "undo", "action_id": out["id"]}], action_id=out["id"], version=out["version"])
    return f"Fixed {field} on your draft (action {out['id']}); it is still waiting for you to confirm. Source: your draft. Next: check the card and confirm."


TOOLS: List[Tool] = [
    Tool("make_customer_from_lead", "Make a customer account from a lead (or link the lead to a customer that already exists, give `account`). Nothing is sent and nothing goes to Sage or monday. "
         "The lead is kept. Use it for 'turn this lead into a customer', 'they said yes'.",
         {"lead": _s("The lead's number, or its company or contact name"), "account": _s("An existing customer to link to instead of making a new one (optional)"),
          "mark_won": {"type": "boolean", "description": "Also mark the lead Won (only if the user said they won it)"}},
         make_customer_from_lead, write=True, min_role="OPERATOR", required=["lead"], check=_check_lead, summarize=_summary_lead),
    Tool("link_mail_to_company", "Say which customer or vendor an email belongs to, so it shows on that company's page. Only that one email is moved.",
         {"mail": _s("The email's number, or a few words of its subject or sender"), "company": _s("The customer or vendor it belongs to")},
         link_mail_to_company, write=True, min_role="OPERATOR", required=["mail", "company"], check=_check_mail,
         summarize=lambda a: f"Put email {a.get('mail')} on the page of {a.get('company')}\nOnly this email. Nothing is sent."),
    Tool("who_owes_us", "Who owes Allied money: open customer invoices from the last Sage import, biggest first, with what is late. Managers and administrators only; others get a plain no.",
         {"customer": _s("A customer name to look at, blank for everyone")}, who_owes_us),
    Tool("fix_my_last_card", "Fix one part of the user's own waiting draft (their newest unless an id is given): a typo, a date, a name. Nothing is sent. Use it for 'fix the typo in my last card'.",
         {"field": _s("The wording to change: body, subject, text, note or description (never a recipient, address or number)"), "text": _s("The new text"), "action": _s("The draft's id (optional)")}, fix_my_last_card, required=["field", "text"]),
]
