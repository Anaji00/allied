"""One "find it" tool for the assistant: a customer, job, quote request, order, shipment, vendor job, file, board row or person by words, with
a close-spelling fallback ("Acme Stel" finds "Acme Steel"). It reads the app's own copy (app/services/search.py), never monday or Sage, and
every line says where the record is, so the answer has a source and a button that opens it. Reads only: nothing is changed or sent."""

import difflib
import re
import unicodedata
from typing import Any, Dict, List

from app.services.assistant.tools import Tool, _s, add_card

_PER_GROUP = 5
_CARDS = 3


def _staff(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("OPERATOR", "MANAGER", "ADMIN")


def _names(user: Dict[str, Any]) -> List[str]:
    """Names a person might have meant: customers (and, for staff, vendors) from the app's own records."""
    from app.services import contacts

    out: List[str] = []
    for kind in ("customer", "vendor") if _staff(user) else ("customer",):
        try:
            out += [str(r["name"]) for r in contacts.listing(kind, limit=1000)["items"] if r.get("name")]
        except Exception:  # noqa: BLE001 - a lookup that fails only means no suggestion
            continue
    return list(dict.fromkeys(out))


_DIRECTIONS = {"north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest", "n", "s", "e", "w", "ne", "nw", "se", "sw",
               "central", "upper", "lower", "inner", "outer", "mid", "midwest", "plant", "mill", "unit", "building", "bldg"}
_SUFFIXES = {"inc", "co", "corp", "corporation", "company", "llc", "ltd", "lp", "the", "and"}
_TYPO = 0.85


def _marker(word: str) -> str:
    """The site/unit word this is ("southwest" for "soutwest"), or "" when it is an ordinary word. Directions, numbers and anything with a digit count."""
    if word in _DIRECTIONS or any(ch.isdigit() for ch in word):
        return word
    best = max(((difflib.SequenceMatcher(None, word, d).ratio(), d) for d in _DIRECTIONS if len(d) >= 4), default=(0.0, ""))
    return best[1] if best[0] >= _TYPO and len(word) >= 4 else ""


def _fold(text: Any) -> str:
    """Lower case with accents taken off (Müller is muller, Peña is pena), so a typed name finds the listed one either way."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).casefold()


def _words(text: str) -> List[str]:
    return [w for w in "".join(c if c.isalnum() else " " for c in _fold(text)).split()]


def _typo_of(typed: str, name: str) -> bool:
    """True only when `typed` is `name` with spelling slips (a letter off, a letter missing). A different direction, number or plant word
    makes it a different company, however alike the letters are: 'IKO Southeast' is never a typo of 'IKO Southwest'."""
    a, b = _words(typed), _words(name)
    if not a or not b:
        return False
    if sorted(_marker(w) for w in a if _marker(w)) != sorted(_marker(w) for w in b if _marker(w)):
        return False
    sim = lambda x, y: x == y or (len(x) >= 4 and difflib.SequenceMatcher(None, x, y).ratio() >= _TYPO)    # noqa: E731
    left = list(b)
    for w in a:                                                  # each typed word must be a word of the name, spelt right or nearly
        hit = next((x for x in left if x == w), None) or next((x for x in left if sim(w, x)), None)
        if hit is None:
            return False
        left.remove(hit)
    return all(x in _SUFFIXES for x in left)                      # what is left of the name may only be "Inc." and the like


def close_names(term: str, names: List[str], n: int = 3) -> List[str]:
    """Names that are the typed name with spelling slips; never a different site, unit or company that merely looks alike."""
    low = " ".join(_fold(term).split())
    if len(low) < 3:
        return []
    out: List[str] = []
    for name in names:
        if name not in out and _typo_of(low, name):
            out.append(name)
    return out[:n]


def find_anything(args: Dict[str, Any], user: Dict[str, Any]) -> str:
    from app.services import search

    term = " ".join(str(args.get("search") or "").split())[:100]
    if len(term) < 2:
        raise ValueError("Give a few letters to look for.")
    note = ""
    found = search.search(term, limit=_PER_GROUP, staff=_staff(user), manager=str(user.get("role") or "").upper() in ("MANAGER", "ADMIN"))
    if not found["total"]:
        close = close_names(term, _names(user))
        if len(close) == 1:                                    # one clear resemblance: search for it, and say so
            note = f"No exact match for '{term}'; showing '{close[0]}' (close spelling).\n"
            found = search.search(close[0], limit=_PER_GROUP, staff=_staff(user), manager=str(user.get("role") or "").upper() in ("MANAGER", "ADMIN"))
        elif close:
            return f"Nothing matches '{term}'. Did you mean: {', '.join(close)}? Ask the user which; do not guess."
    if not found["total"]:
        return f"Nothing matches '{term}' in jobs, quotes, orders, shipments, vendor jobs, files, boards or people."
    lines, shown = [], 0
    for g in found["groups"]:
        for h in g["hits"][:_PER_GROUP]:
            lines.append(f"- [{g['label']}] {h['title']} | {h['sub']} | ref {h['ref']} | {h.get('where') or ''}")
            if shown < _CARDS and h.get("link") and g["type"] not in ("comment", "file"):
                shown += 1
                add_card("record", h["title"], f"{h['sub']} · {h.get('where') or g['label']}", [{"label": "Open", "action": "open", "href": h["link"]}],
                         record={"type": g["type"], "id": str(h["ref"])})
    more = found["total"] - len(lines)
    return note + "\n".join(lines) + (f"\n(+{more} more)" if more > 0 else "") + "\nSource: Allied Operations' own records (search)."


def _flat(text: Any) -> str:
    """A part number without spaces, dashes or case, so 'ab-123', 'AB 123' and 'AB123' are the same."""
    return "".join(c for c in str(text or "").casefold() if c.isalnum())


def _qty(v: Any) -> str:
    return str(v).rstrip("0").rstrip(".") if isinstance(v, (int, float, str)) and str(v) else ""


def _same(value: Any, keys: set, exact: bool) -> bool:
    f = _flat(value)
    return bool(f) and (f in keys if exact else any(k in f for k in keys))


def _in_text(text: Any, term: str, flat: str, exact: bool) -> bool:
    """The part number inside free text. With an exact part it must stand alone (AB-12 is not in AB-120), spaces and dashes aside."""
    if not text:
        return False
    if not exact:
        return flat in _flat(text)
    runs = [r for r in "".join(c if c.isalnum() else " " for c in str(term).casefold()).split() if r]
    if not runs:
        return False
    pattern = r"(?<![a-z0-9])" + "[^a-z0-9]*".join(re.escape(r) for r in runs) + r"(?![a-z0-9])"
    return re.search(pattern, str(text).casefold()) is not None


def find_part(args: Dict[str, Any], user: Dict[str, Any]) -> str:
    """A part by its number or a few words of its description: what it is, and which orders and purchase orders use it. Reads the catalogue and the app's own
    orders and POs. Price and cost are for managers; an operator or viewer gets the part, its description, unit and where it is used, never a number in money."""
    from app.core.container import get_entity_matcher
    from app.core.money_view import sees_order_money, sees_po_money
    from app.models.db_models import OrderDB, PurchaseOrderDB, JobDB
    from app.core.database import SessionLocal

    term = " ".join(str(args.get("part") or args.get("search") or "").split())[:80]
    flat = _flat(term)
    if len(flat) < 2:
        raise ValueError("Give the part number or a few words of its description.")
    words = [w for w in _words(term) if w]
    cache = get_entity_matcher().items_cache or {}
    hits = [it for key, it in cache.items() if _flat(key) == flat]
    if not hits:
        hits = [it for key, it in cache.items() if flat in _flat(key) or (words and all(w in f"{key} {it.get('description') or ''}".casefold() for w in words))]
    hits = hits[:5]
    money, staff = sees_order_money(user), _staff(user)
    lines: List[str] = []
    for it in hits:
        iid = str(it.get("item_id") or "")
        bits = [it.get("description") or "", f"unit {it['uom']}" if it.get("uom") else "", f"on hand {it['stock_on_hand']}" if staff and it.get("stock_on_hand") not in (None, "") else "",
                f"vendor {it['preferred_vendor']}" if staff and it.get("preferred_vendor") else "", f"list price {it['base_price']}" if money and it.get("base_price") else "",
                f"cost {it['standard_cost']}" if money and it.get("standard_cost") else ""]
        lines.append(f"- [Part] {iid} | " + " | ".join(b for b in bits if b))
        add_card("record", f"Part {iid}", str(it.get("description") or ""), [{"label": "Open", "action": "open", "href": f"/orders?kind=product&ref={iid}"}], record={"type": "product", "id": iid})
    exact = bool(hits)                       # a part that exists is matched exactly; only when nothing exact is found is a piece of a number searched for
    keys = {_flat(it.get("item_id")) for it in hits} or {flat}
    used: List[str] = []
    with SessionLocal() as db:
        for o in db.query(OrderDB).filter(OrderDB.retired_at.is_(None)).order_by(OrderDB.created_at.desc()).limit(400).all():
            for ln in o.line_items or []:
                if isinstance(ln, dict) and any(_same(ln.get(k), keys, exact) for k in ("item_id", "part", "part_number", "drawing_ref")) or (
                        isinstance(ln, dict) and _in_text(ln.get("raw_item_text"), term, flat, exact)):
                    q = _qty(ln.get("quantity") or ln.get("qty"))
                    used.append(f"- [Order] PO {o.customer_po_number} | {o.customer_name} | {o.status}{' | qty ' + q if q else ''} | ref {o.sales_order_number}")
                    break
        if staff:
            jobs = {j.id: j.ref for j in db.query(JobDB).all()}
            for po in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.cancelled_at.is_(None)).order_by(PurchaseOrderDB.id.desc()).limit(400).all():
                for ln in po.lines or []:
                    if isinstance(ln, dict) and (_same(ln.get("item"), keys, exact) or _in_text(ln.get("description"), term, flat, exact)):
                        q = _qty(ln.get("qty") or ln.get("quantity"))
                        used.append(f"- [PO] {po.po_number or 'draft'} | {po.vendor} | {po.status} | job {jobs.get(po.job_id, po.job_id)}{' | qty ' + q if q else ''}"
                                    + (f" | unit cost {ln.get('unit_cost')}" if sees_po_money(user) and ln.get("unit_cost") is not None else ""))
                        break
    if not lines and not used:
        return f"No part or order line matches '{term}'. Check the number, or give a few words of the description."
    out = lines[:5] + (["Used on:"] + used[:8] if used else ["Not used on any order or purchase order yet."])
    if len(used) > 8:
        out.append(f"(+{len(used) - 8} more)")
    if not money:
        out.append("(Prices and costs are for managers.)")
    return "\n".join(out) + "\nSource: Allied Operations' own catalogue, orders and purchase orders."


TOOLS: List[Tool] = [
    Tool("find_anything", "Find a customer, job, quote request (RFQ), order, shipment, vendor job, file, board row or person from a few words, even if spelt a little wrong. "
         "Use it first when the user names something and you do not have its reference. Several matches: ask which one.",
         {"search": _s("A name, reference, PO number, part or a few words")}, find_anything, required=["search"]),
    Tool("find_part", "Look up a part by its part number (dashes and spaces do not matter) or a few words of its description: what it is and which orders and purchase orders use it. "
         "Use it for 'what is part X', 'where is X used', 'do we have X'.",
         {"part": _s("The part number or a few words of the description")}, find_part, required=["part"]),
]
