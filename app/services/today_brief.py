"""GET /today/brief: three to five plain lines, each with a count and a link or action, for the person's role. No money for operators or viewers. Reading only."""
from decimal import Decimal
from typing import Any, Dict, List, Optional

VIEWS = ("operator", "secretary", "manager")


def _card(key: str, text: str, count: int, link: str, tone: str = "normal", action: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"key": key, "text": text, "count": count, "link": link, "tone": tone, "action": action}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def view_for(user: Dict[str, Any], asked: str = "") -> str:
    role = str(user.get("role") or "VIEWER").upper()
    asked = (asked or "").lower()
    if role in ("MANAGER", "ADMIN"):
        return asked if asked in VIEWS else "manager"
    return "secretary" if asked == "secretary" else "operator"                  # a manager's money view is never given to anyone else


def _keys_above(user: Dict[str, Any]) -> set:
    """The item_keys of the rows on the person's day (Needs you, Waiting on others) and everyone's waiting list, so the brief leaves out what those lists already say."""
    try:
        from app.services import my_day, today_cache

        got = today_cache.serve("my_day", user, lambda: my_day.items(user), {"items": []})
        return {r["item_key"] for r in got.get("items", []) if r.get("item_key") and r.get("kind") in my_day._RANK}
    except Exception:  # noqa: BLE001 - the brief works without it
        return set()


def _late_not_above(late: Dict[Any, Any], above: set) -> Dict[Any, Any]:
    """Late vendor orders whose purchase order (or vendor order) is not already a row on the day list."""
    if not late or not above:
        return late
    from app.core.database import SessionLocal
    from app.models.db_models import VendorJobDB

    with SessionLocal() as db:
        po_of = {i: po for i, po in db.query(VendorJobDB.id, VendorJobDB.purchase_order_id).filter(VendorJobDB.id.in_([int(k) for k in late if str(k).isdigit()]))}
    return {k: v for k, v in late.items() if (f"po:{po_of.get(int(k))}" if po_of.get(int(k)) else f"vendor_job:{k}") not in above}


def build(user: Dict[str, Any], view: str = "") -> Dict[str, Any]:
    role = str(user.get("role") or "VIEWER").upper()
    if role == "VIEWER":
        return {"view": "viewer", "headline": "Nothing is assigned to a viewer.", "cards": [], "count": 0}
    v = view_for(user, view)
    money = role in ("MANAGER", "ADMIN") and v == "manager"
    email = (user.get("email") or "").strip().lower()
    cards: List[Dict[str, Any]] = []

    from app.services import handoffs, quiet_customers
    from app.services.assistant import agent
    from app.services.coordination import rfqs

    above = _keys_above(user)                                                       # items the day list already shows: the brief never repeats them
    notes = handoffs.for_me(user)
    if notes:
        n = notes[0]
        cards.append(_card("handoffs", f"{n['from_name'] or n['from']} handed you something: {n['note'][:120]}" + (f" (and {len(notes) - 1} more)" if len(notes) > 1 else ""), len(notes), n["link"], "amber",
                           {"label": "Mark it read", "method": "POST", "path": f"/api/v1/hand-offs/{n['id']}/read"}))
    open_rfqs = rfqs.list_rfqs(open_only=True, owner=None, limit=500)
    unowned = [r for r in open_rfqs if not (r.get("owner_email") or "").strip() and f"rfq:{r.get('number')}" not in above]
    mine = [r for r in open_rfqs if (r.get("owner_email") or "").strip().lower() == email and f"rfq:{r.get('number')}" not in above]
    if v in ("secretary", "manager") and unowned:
        cards.append(_card("new_requests", f"{_plural(len(unowned), 'new quote request has', 'new quote requests have')} nobody on it", len(unowned), "/rfqs?owner=none", "amber"))
    if v in ("operator", "manager") and mine:
        cards.append(_card("quotes_to_send", f"You have {_plural(len(mine), 'quote to send', 'quotes to send')}", len(mine), "/rfqs?owner=me"))
    try:
        from app.services import lateness

        late = _late_not_above(lateness.for_vendor_jobs(), above)
        if late and v != "secretary":
            worst = max(late.values(), key=lambda x: x["days_late"])
            cards.append(_card("vendors_late", f"{_plural(len(late), 'vendor order is', 'vendor orders are')} late; the worst is {worst['text']}", len(late), "/vendors", "red"))
    except Exception:  # noqa: BLE001 - one card never breaks the brief
        pass
    drafts = agent.pending(user)
    if drafts:
        cards.append(_card("drafts_to_approve", f"{_plural(len(drafts), 'draft is', 'drafts are')} waiting for your OK", len(drafts), "/inbox"))
    if money:
        from app.services import my_day, payments, today_cache

        got = today_cache.serve("my_day", user, lambda: my_day.items(user), {"items": []})
        approvals = [r for r in got.get("items", []) if r.get("kind") == "approval"]
        if approvals:
            cards.append(_card("approvals", f"{_plural(len(approvals), 'thing needs', 'things need')} your approval", len(approvals), "/today", "amber"))
        due = payments.due_list()
        if due:
            total = sum((Decimal(str(r["amount"])) for r in due), Decimal(0))
            cards.append(_card("payments_due", f"{_plural(len(due), 'vendor payment is', 'vendor payments are')} due, ${total:,.2f} in all", len(due), "/payments", "amber"))
    if money:                                                                       # managers and administrators push; the count is the one the boards page and Admin show
        from app.services import monday_push

        staged = monday_push.staged_counts()["total"]
        if staged:
            cards.append(_card("staged_changes", f"{_plural(staged, 'change is', 'changes are')} staged for monday, waiting for a push", staged, "/boards", "amber"))
    quiet = quiet_customers.quiet(limit=50)
    if quiet:
        cards.append(_card("quiet_customers", f"{_plural(len(quiet), 'customer has', 'customers have')} gone quiet; longest {quiet[0]['days_since_last_touch']} days", len(quiet), "/customers?quiet=1"))
    cards = cards[:5]
    headline = f"{_plural(len(cards), 'thing', 'things')} to look at." if cards else "Nothing is waiting on you right now."
    return {"view": v, "headline": headline, "count": len(cards), "cards": cards, "money_shown": money}
