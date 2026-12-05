"""The per-item quote sheet: from a vendor's part cost to three customer-price options for each item.

  part cost     = quantity x vendor unit cost
  tariff        = part cost x NON_US_TARIFF_PERCENT (only when the vendor is outside the US; none for a US vendor)
  freight share = the forwarder's freight x this item's share (by weight; by value when a weight is missing)
  subtotal      = part cost + tariff + freight share
  Allied tax    = subtotal x ALLIED_TAX_PERCENT / 100   (6.4: the subtotal is multiplied by 1.064, as on the owner's cost sheet)
  TOTAL COST    = subtotal + Allied tax
  options       = TOTAL COST x each multiplier in MARKUP_MULTIPLIERS (1.8, 2.0, 2.5): what Allied may charge the customer

Everything is USD (no conversion). Money is Decimal, each item is rounded to the cent (half up), and the sheet totals are the sums of the rounded items, so they always add up. A figure that is not known (the vendor's
country, the freight) is shown as unknown and the item is marked not firm; it is never treated as zero. Destination inland freight is NOT part of the quote: it is added at invoicing.
Nothing here reads a database, sends anything or calls an AI."""
import csv
import os
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from app.config import settings

CENT = Decimal("0.01")
NEEDS_CONFIRM = "needs a person to confirm"
MAX_ITEMS = 200


class QuoteError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# ----------------------------------------------------------------------------------------------------------------------------------------- settings

def _pct(value: Any, name: str) -> Decimal:
    try:
        d = Decimal(str(value).strip().rstrip("%"))
    except (InvalidOperation, ValueError):
        raise QuoteError(500, f"The setting {name} is not a number.")
    if not d.is_finite() or d < 0 or d > 1000:
        raise QuoteError(500, f"The setting {name} must be between 0 and 1000.")
    return d


def tax_percent() -> Decimal:
    return _pct(settings.ALLIED_TAX_PERCENT, "ALLIED_TAX_PERCENT")


def tariff_percent() -> Decimal:
    return _pct(settings.NON_US_TARIFF_PERCENT, "NON_US_TARIFF_PERCENT")


def multipliers() -> List[Decimal]:
    out: List[Decimal] = []
    for part in str(settings.MARKUP_MULTIPLIERS or "").split(","):
        if not part.strip():
            continue
        try:
            m = Decimal(part.strip().lower().lstrip("x"))
        except (InvalidOperation, ValueError):
            raise QuoteError(500, "The setting MARKUP_MULTIPLIERS must be numbers like 1.8,2.0,2.5.")
        if not m.is_finite() or m < 1 or m > 20:
            raise QuoteError(500, "Each markup multiplier must be between 1 and 20.")
        out.append(m)
    if not out or len(out) > 6:
        raise QuoteError(500, "The setting MARKUP_MULTIPLIERS must hold 1 to 6 numbers like 1.8,2.0,2.5.")
    return out


def approvers() -> List[str]:
    return [e.strip().lower() for e in str(settings.QUOTE_APPROVERS or "").split(",") if "@" in e]


def may_pick(user: Dict[str, Any]) -> bool:
    """Only the people named in QUOTE_APPROVERS (Athish, Doug) and administrators choose a price option."""
    return str(user.get("email") or "").strip().lower() in approvers() or str(user.get("role") or "").upper() == "ADMIN"


def may_see(user: Dict[str, Any]) -> bool:
    """Cost, tariff, freight and the multipliers: approvers, managers and administrators only."""
    return may_pick(user) or str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


# ------------------------------------------------------------------------------------------------------------------------------- the vendor's country

_US = {"usa", "us", "u.s.a.", "u.s.", "united states", "united states of america"}
_ABROAD = {"china", "taiwan", "india", "vietnam", "korea", "south korea", "japan", "germany", "italy", "france", "spain", "turkey", "thailand", "mexico", "canada", "indonesia", "malaysia", "brazil", "poland",
           "united kingdom", "uk", "england", "netherlands", "belgium", "sweden", "czech republic", "hong kong", "singapore", "philippines", "pakistan", "bangladesh", "portugal", "romania"}
_names_cache: Dict[str, Any] = {"stamp": None, "map": {}}
_SUFFIX = {"ltd", "limited", "inc", "incorporated", "co", "company", "corp", "corporation", "llc", "llp", "plc", "gmbh", "the", "and"}


def _toks(s: Any) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", str(s or "").casefold()) if w not in _SUFFIX)


def country_of(address: Any) -> Optional[str]:
    """"US" when the address ends in USA (or the United States), "NON_US" when it ends in another country, None when it names no country (a state and a zip alone is not enough to say)."""
    tokens = [t.strip().strip('"').casefold() for t in str(address or "").replace("\n", ",").split(",") if t.strip()]
    for tok in reversed(tokens[-2:]):
        word = re.sub(r"\s+", " ", re.sub(r"[^a-z. ]", "", tok)).strip()
        if word in _US:
            return "US"
        if word in _ABROAD:
            return "NON_US"
    return None


def _master() -> Dict[frozenset, Optional[str]]:
    path = settings.MASTER_VENDORS_PATH
    try:
        stamp = (str(path), os.path.getmtime(path))
    except OSError:
        return {}
    if _names_cache["stamp"] != stamp:
        found: Dict[frozenset, set] = {}
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                c = country_of(row.get("vendor_address"))
                for name in (row.get("vendor_id"), row.get("vendor_name")):
                    k = _toks(name)
                    if k:
                        found.setdefault(k, set()).add(c)
        _names_cache.update(stamp=stamp, map={k: (next(iter(v)) if len(v) == 1 else None) for k, v in found.items()})
    return _names_cache["map"]


def vendor_names() -> List[str]:
    """Every vendor id and name in the vendor master (read only), for checking that none reaches a customer."""
    out: List[str] = []
    try:
        with open(settings.MASTER_VENDORS_PATH, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                out += [str(row.get(k) or "").strip() for k in ("vendor_id", "vendor_name")]
    except OSError:
        pass
    return sorted({n for n in out if n})


def vendor_origin(vendor: Any) -> Optional[str]:
    """"US", "NON_US" or None (not in the vendor master, or no country in its address). The same whole name is required: "KWS" is not "KWS Steel"."""
    return _master().get(_toks(vendor))


# ----------------------------------------------------------------------------------------------------------------------------------------- the formula

def _dec(value: Any, what: str, allow_none: bool = False) -> Optional[Decimal]:
    if value in (None, ""):
        if allow_none:
            return None
        raise QuoteError(422, f"Give the {what}.")
    try:
        from app.core.money import parse_amount

        d = parse_amount(value, what)
    except ValueError as exc:
        raise QuoteError(422, str(exc))
    except Exception:  # noqa: BLE001
        try:
            d = Decimal(str(value).replace(",", "").replace("$", "").strip())
        except (InvalidOperation, ValueError):
            raise QuoteError(422, f"The {what} is not a number.")
    if not d.is_finite():
        raise QuoteError(422, f"The {what} is not a number.")
    return d


def _q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _s(d: Optional[Decimal]) -> Optional[str]:
    return None if d is None else f"{d:f}"


def split_freight(freight: Optional[Decimal], items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Each item's freight share. An item may carry a share typed by hand ("override", with a note): those are taken as they are and the rest of the freight is split among the other items by the usual rule.
    {shares, basis, note}."""
    typed = [i for i, it in enumerate(items) if it.get("override") is not None]
    if not typed:
        return _split_auto(freight, items)
    rest = [i for i in range(len(items)) if i not in typed]
    spent = sum((items[i]["override"] for i in typed), Decimal(0))
    shares: List[Optional[Decimal]] = [None] * len(items)
    for i in typed:
        shares[i] = items[i]["override"]
    note = f"{len(typed)} item(s) have a freight share typed by hand."
    if freight is None:
        return {"shares": shares, "basis": "typed", "note": note + " The rest of the freight is not known yet, so the other items are not firm."}
    left = freight - spent
    if left < 0:
        raise QuoteError(422, f"The freight shares typed by hand ({spent:f}) add up to more than the freight ({freight:f}).")
    if not rest:
        if left != 0:
            raise QuoteError(422, f"Every item has a freight share typed by hand, so they must add up to the freight ({freight:f}); they add up to {spent:f}.")
        return {"shares": shares, "basis": "typed", "note": note}
    sub = _split_auto(left, [items[i] for i in rest])
    for k, i in enumerate(rest):
        shares[i] = sub["shares"][k]
    return {"shares": shares, "basis": f"{sub['basis']} and typed", "note": " ".join(x for x in (note, sub["note"]) if x)}


def _split_auto(freight: Optional[Decimal], items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Each item's share of the shipment's freight, in cents that add up to the freight exactly. By weight when every item has a weight, else by value. {shares: [Decimal|None], basis, note}."""
    n = len(items)
    if freight is None:
        return {"shares": [None] * n, "basis": None, "note": "Freight is not known yet: no share was added, and the options are not firm."}
    if n == 1:
        return {"shares": [freight], "basis": "single item", "note": None}
    weights = [it.get("weight") for it in items]
    values = [it["value"] for it in items]
    if all(w is not None and w > 0 for w in weights):
        basis, base, note = "weight", weights, None
    elif sum(values) > 0:
        basis, base = "value", values
        note = "Freight was split by value because an item has no weight." if any(w is None or w <= 0 for w in weights) else None
    else:
        basis, base, note = "equal", [Decimal(1)] * n, "No weights or values to split the freight by: it was split equally."
    total = sum(base)
    exact = [freight * b / total for b in base]
    shares = [e.quantize(CENT, rounding="ROUND_DOWN") for e in exact]                    # largest remainder: the leftover cents go to the items that lost the most
    left = int(((freight - sum(shares)) / CENT).to_integral_value())
    order = sorted(range(n), key=lambda i: exact[i] - shares[i], reverse=True)
    for i in order[:max(left, 0)]:
        shares[i] += CENT
    return {"shares": shares, "basis": basis, "note": note}


def compute(items: List[Dict[str, Any]], freight: Any = None, *, tax: Optional[Decimal] = None, tariff: Optional[Decimal] = None, mults: Optional[List[Decimal]] = None) -> Dict[str, Any]:
    """The sheet. Each item: {description, quantity, unit_cost, vendor?, origin? ("US" | "NON_US", wins over the vendor), weight? (the item's TOTAL weight, any one unit across the sheet)}.
    Returns {items, options, totals, freight, freight_basis, notes, all_firm}. Nothing is saved."""
    if not items:
        raise QuoteError(422, "Add at least one item.")
    if len(items) > MAX_ITEMS:
        raise QuoteError(422, f"A sheet can hold at most {MAX_ITEMS} items.")
    tax = tax_percent() if tax is None else tax
    tariff = tariff_percent() if tariff is None else tariff
    mults = multipliers() if mults is None else mults
    fr = _dec(freight, "freight", allow_none=True)
    fr = None if fr is None else _q(fr)
    if fr is not None and fr < 0:
        raise QuoteError(422, "The freight cannot be negative.")
    work: List[Dict[str, Any]] = []
    for i, it in enumerate(items, start=1):
        qty = _dec(it.get("quantity"), f"quantity on item {i}")
        cost = _dec(it.get("unit_cost"), f"unit cost on item {i}")
        if qty <= 0:
            raise QuoteError(422, f"The quantity on item {i} must be above zero.")
        if cost < 0:
            raise QuoteError(422, f"The unit cost on item {i} cannot be negative.")
        w = _dec(it.get("weight"), f"weight on item {i}", allow_none=True)
        origin = str(it.get("origin") or "").strip().upper().replace("-", "_") or None
        if origin not in (None, "US", "NON_US"):
            raise QuoteError(422, f"The origin on item {i} must be US or NON_US (or blank).")
        origin_source = "set on the item" if origin else None
        conflict = None
        if origin is None and it.get("vendor"):
            origin = vendor_origin(it.get("vendor"))
            origin_source = "the vendor's address" if origin else None
        elif origin and it.get("vendor"):
            theirs = vendor_origin(it.get("vendor"))
            if theirs and theirs != origin:                                  # the typed origin differs from where the vendor is: the vendor's country decides unless a written reason (and a manager) says otherwise
                why = " ".join(str(it.get("origin_note") or "").split())
                if len(why) >= 4:
                    conflict = f"The origin typed on this item ({origin}) differs from the vendor's address ({theirs}); kept because: {why[:150]}"
                else:
                    conflict = f"The origin typed on this item ({origin}) differs from the vendor's address ({theirs}), so the vendor's country is used until a manager writes a reason."
                    origin, origin_source = theirs, "the vendor's address (the typed origin differed)"
        fo = _dec(it.get("freight_override"), f"freight share on item {i}", allow_none=True)
        if fo is not None:
            if fo < 0:
                raise QuoteError(422, f"The freight share on item {i} cannot be negative.")
            if len(" ".join(str(it.get("freight_note") or "").split())) < 4:
                raise QuoteError(422, f"Write a short note saying why the freight share on item {i} is typed by hand.")
            fo = _q(fo)
        work.append({"i": i, "src": it, "qty": qty, "cost": cost, "value": _q(qty * cost), "weight": w, "origin": origin, "origin_source": origin_source, "override": fo, "conflict": conflict})
    split = split_freight(fr, work)
    out_items: List[Dict[str, Any]] = []
    totals = {"part_cost": Decimal(0), "tariff": Decimal(0), "freight": Decimal(0), "tax": Decimal(0), "total_cost": Decimal(0)}
    opt_totals = [Decimal(0) for _ in mults]
    for w, share in zip(work, split["shares"]):
        unknown: List[str] = []
        if w["origin"] is None:
            unknown.append("tariff")
        if share is None:
            unknown.append("freight")
        duty = None if w["origin"] is None else (_q(w["value"] * tariff / 100) if w["origin"] == "NON_US" else Decimal("0.00"))
        subtotal = w["value"] + (duty or Decimal(0)) + (share or Decimal(0))
        tax_amt = _q(subtotal * tax / 100)
        total_cost = subtotal + tax_amt
        options = [{"name": f"x{m.normalize():f}" if m != m.to_integral_value() else f"x{int(m)}", "multiplier": f"{m:f}", "price": _s(_q(total_cost * m))} for m in mults]
        firm = not unknown
        src = w["src"]
        out_items.append({"item": w["i"], "item_id": (str(src.get("item_id") or "").strip().upper()[:40] or None), "description": str(src.get("description") or "")[:500], "vendor": str(src.get("vendor") or "")[:256] or None, "quantity": f"{w['qty']:f}", "unit_cost": _s(w["cost"]),
                          "part_cost": _s(w["value"]), "origin": w["origin"], "origin_source": w["origin_source"], "origin_conflict": w.get("conflict"), "tariff": _s(duty), "weight": _s(w["weight"]), "freight_share": _s(share), "freight_typed": w["override"] is not None, "freight_note": (" ".join(str(src.get("freight_note") or "").split())[:200] or None) if w["override"] is not None else None,
                          "subtotal": _s(subtotal), "tax": _s(tax_amt), "total_cost": _s(total_cost), "options": options, "firm": firm,
                          "excludes": unknown, "note": ("Left out because it is not known (not zero): " + " and ".join(unknown) + ".") if unknown else None,
                          "check": src.get("check") or None})
        totals["part_cost"] += w["value"]
        totals["tariff"] += duty or Decimal(0)
        totals["freight"] += share or Decimal(0)
        totals["tax"] += tax_amt
        totals["total_cost"] += total_cost
        for k, o in enumerate(options):
            opt_totals[k] += Decimal(o["price"])
    notes = [n for n in (split["note"],) if n]
    return {"items": out_items, "freight": _s(fr), "freight_basis": split["basis"], "tax_percent": f"{tax:f}", "tariff_percent": f"{tariff:f}",
            "totals": {**{k: _s(v) for k, v in totals.items()}, "options": [{"multiplier": f"{m:f}", "price": _s(t)} for m, t in zip(mults, opt_totals)]},
            "all_firm": all(it["firm"] for it in out_items), "notes": notes,
            "reminder": "Destination inland freight is not in these prices. It is added at invoicing and told to the customer beforehand."}
