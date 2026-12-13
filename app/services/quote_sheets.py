"""Saved quote sheets: the per-item sheet (see quote_sheet.py for the formula), its approval by Athish or Doug, and who may see it.

Stored in the existing landed_cost_sheets table (no migration): a quote sheet keeps its inputs, picks and approval in the `lines` JSON as {"kind": "quote_sheet", ...}. The prices are worked out from the inputs
each time the sheet is read, until it is APPROVED; an approved sheet is frozen (what it showed when it was approved is stored), and only a manager or administrator can reopen it, with a written reason.
Money is for people who may see it (approvers, managers, administrators); everyone else gets the item names and quantities with null where a figure would be (null, not removed, so the shapes hold)."""
import threading
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.core.money import safe_text
from app.models.db_models import LandedCostSheetDB
from app.services import quote_sheet as qs
from app.services.quote_sheet import QuoteError

KIND = "quote_sheet"
_ITEM_KEYS = ("description", "quantity", "unit_cost", "vendor", "origin", "origin_note", "weight", "item_id", "freight_override", "freight_note", "check", "confirmed_by", "confirmed_at")
_MONEY_KEYS = ("unit_cost", "part_cost", "tariff", "weight", "freight_override", "freight_share", "subtotal", "tax", "total_cost", "options", "origin", "origin_source", "vendor", "freight_note")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_items(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise QuoteError(422, "Add at least one item.")
    if len(raw) > qs.MAX_ITEMS:
        raise QuoteError(422, f"A sheet can hold at most {qs.MAX_ITEMS} items.")
    out = []
    for i, it in enumerate(raw, start=1):
        if not isinstance(it, dict):
            raise QuoteError(422, f"Item {i} is not an item.")
        out.append({k: (str(v)[:500] if isinstance(v, (str, int, float, Decimal)) and not isinstance(v, bool) else None) for k, v in it.items() if k in _ITEM_KEYS})
    return out


def _body(row: LandedCostSheetDB) -> Dict[str, Any]:
    b = row.lines
    if not isinstance(b, dict) or b.get("kind") != KIND:
        raise QuoteError(404, "No such quote sheet.")
    return b


def _row(db, sheet_id: int) -> LandedCostSheetDB:
    row = db.get(LandedCostSheetDB, sheet_id)
    if row is None:
        raise QuoteError(404, "No such quote sheet.")
    _body(row)
    return row


def _save(row: LandedCostSheetDB, body: Dict[str, Any], calc: Optional[Dict[str, Any]] = None) -> None:
    row.lines = body
    if calc:
        t = calc["totals"]
        row.tariff_total, row.landed_total = Decimal(t["tariff"]), Decimal(t["total_cost"])
        row.tariff_unknown = any(it["tariff"] is None for it in calc["items"])
    row.picked_tier = "APPROVED" if body.get("approved") else None


def _check_links(rfq_id: Any, job_id: Any) -> None:
    from app.services.coordination import jobs, rfqs

    try:
        if rfq_id:
            rfqs.get(rfq_id)
        if job_id:
            jobs.get(job_id)
    except (LookupError, ValueError) as exc:
        raise QuoteError(404, str(exc).strip("'\"") or "No such job or request.")


def prefill(rfq_id: Any) -> Dict[str, Any]:
    """The RFQ's items as the start of a sheet: description and quantity, costs left for the person (never guessed)."""
    from app.services.coordination import rfqs

    try:
        r = rfqs.get(rfq_id)
    except (LookupError, ValueError):
        raise QuoteError(404, "No such request.")
    items = [{"description": str(i.get("description") or "")[:300], "quantity": str(i.get("quantity") or 1), "unit_cost": None, "vendor": None, "origin": None, "weight": None}
             for i in (r.get("items") or []) if isinstance(i, dict) and i.get("description")]
    return {"rfq_id": r["id"], "rfq_number": r.get("number"), "customer": r.get("customer"), "items": items}


def _check_origin_overrides(items: List[Dict[str, Any]], user: Dict[str, Any]) -> None:
    """The vendor's country decides the tariff. An origin typed on an item that differs from it needs a written reason AND a manager or administrator; without both, the vendor's country is used (see quote_sheet.compute)."""
    if str(user.get("role") or "").upper() in ("MANAGER", "ADMIN"):
        return
    for n, it in enumerate(items, start=1):
        if it.get("vendor") and it.get("origin") and str(it.get("origin_note") or "").strip():
            theirs = qs.vendor_origin(it.get("vendor"))
            typed = str(it.get("origin") or "").strip().upper().replace("-", "_")
            if theirs and typed and theirs != typed:
                raise QuoteError(403, f"Item {n}: the origin typed ({typed}) differs from the vendor's address ({theirs}). Only a manager or an administrator can keep a different origin, with the reason written on the item.")


def _scrub(items: List[Dict[str, Any]], note: Any = "") -> None:
    """The descriptions (and the sheet note) may be printed for a customer: refuse a vendor's name, a hint of where it is made, or a cost."""
    from app.services import customer_quote

    pairs = [(f"Item {i}", it.get("description")) for i, it in enumerate(items, start=1)] + ([("The note", note)] if note else [])
    problems = customer_quote.scrub_problems(pairs, [it.get("vendor") for it in items])
    if problems:
        raise QuoteError(422, " ".join(problems))


def create(data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    items = _clean_items(data.get("items"))
    _scrub(items, data.get("note"))
    _check_origin_overrides(items, user)
    calc = qs.compute(items, data.get("freight"))
    _check_links(data.get("rfq_id"), data.get("job_id"))
    body = {"kind": KIND, "v": 1, "items": items, "picks": {}, "approved": None, "note": str(data.get("note") or "")[:500], "history": [{"at": _now(), "by": user.get("email"), "what": "made"}]}
    with SessionLocal() as db:
        row = LandedCostSheetDB(job_id=data.get("job_id"), rfq_id=data.get("rfq_id"), vendor_quote_ref=str(data.get("vendor_quote_ref") or "")[:80] or None, currency="USD",
                                freight=Decimal(calc["freight"]) if calc["freight"] is not None else None, lines=body, tiers=[], created_by=user.get("email"))
        _save(row, body, calc)
        db.add(row)
        db.commit()
        sid = row.id
    audit_log(action="QUOTE_SHEET_MADE", resource_type="QUOTE_SHEET", resource_id=str(sid), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{len(items)} item(s)")
    return view(sid, user)


def _links(rfq_id: Any, job_id: Any) -> Dict[str, Any]:
    """The customer, job reference and request number to show beside the sheet (blank when they cannot be found)."""
    from app.services.coordination import jobs, rfqs

    out: Dict[str, Any] = {"customer": None, "job_ref": None, "rfq_number": None}
    try:
        if rfq_id:
            r = rfqs.get(rfq_id)
            out["rfq_number"], out["customer"] = r.get("number"), r.get("customer") or None
        if job_id:
            j = jobs.get(job_id)
            out["job_ref"] = j.get("ref")
            out["customer"] = out["customer"] or j.get("customer") or None
    except (LookupError, ValueError):
        pass
    return out


def _calc(row: LandedCostSheetDB, body: Dict[str, Any]) -> Dict[str, Any]:
    if body.get("approved"):
        return body["approved"]["snapshot"]
    return qs.compute(body["items"], None if row.freight is None else f"{row.freight:f}")


def view(sheet_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = row.lines
        calc = _calc(row, body)
        approved = body.get("approved")
        see = qs.may_see(user)
        items = []
        for it, src in zip(calc["items"], body["items"]):
            pick = (body.get("picks") or {}).get(str(it["item"]))
            needs = bool(src.get("check") and not src.get("confirmed_by"))
            ov = (pick or {}).get("override")
            row_out = {**it, "picked": pick["multiplier"] if pick else None, "picked_by": pick["by"] if pick else None,
                       "picked_price": ov["price"] if ov else next((o["price"] for o in it["options"] if pick and o["multiplier"] == pick["multiplier"]), None),
                       "price_overridden": bool(ov), "price_note": ov["note"] if ov else None, "needs_confirm": needs, "confirmed_by": src.get("confirmed_by"),
                       "freight_override": src.get("freight_override")}                              # the freight typed for this item (null = split by the formula); send it back in PUT {items} to keep it
            if not see:
                for k in _MONEY_KEYS:
                    row_out[k] = None
                row_out["picked"] = bool(pick)
                row_out["picked_price"] = None
                row_out["price_note"] = None
            items.append(row_out)
        prices_ready = all((body.get("picks") or {}).get(str(i["item"])) for i in calc["items"]) and calc["all_firm"] and not any(i["needs_confirm"] for i in items)
        links = _links(row.rfq_id, row.job_id)
        out = {**links, "locked": bool(approved), "viewer": {"can_see_cost": see, "can_pick": qs.may_pick(user), "can_edit": not approved},
               "id": row.id, "job_id": row.job_id, "rfq_id": row.rfq_id, "vendor_quote_ref": row.vendor_quote_ref, "currency": "USD", "status": "APPROVED" if approved else "DRAFT", "note": body.get("note"),
               "created_by": row.created_by, "created_at": row.created_at.isoformat() if row.created_at else None, "items": items, "all_firm": calc["all_firm"], "ready_to_approve": bool(prices_ready and not approved),
               "approved_by": approved["by"] if approved else None, "approved_at": approved["at"] if approved else None, "notes": calc["notes"], "reminder": calc["reminder"],
               "can_pick": qs.may_pick(user), "can_see_costs": see, "history": body.get("history", [])[-30:],
               "version": version_of(body)}                                       # send it back with a single-item edit (PATCH /quote-sheets/{id}/items/{n}); it moves with every change
        if see:
            out.update(freight=calc["freight"], freight_basis=calc["freight_basis"], tax_percent=calc["tax_percent"], tariff_percent=calc["tariff_percent"], totals=calc["totals"],
                       rules={"tax_percent": calc["tax_percent"], "tariff_percent": calc["tariff_percent"], "multipliers": [o["multiplier"] for o in calc["totals"]["options"]]})
        else:
            out.update(freight=None, freight_basis=None, tax_percent=None, tariff_percent=None, totals=None, rules=None)
        return out


def _editable(row: LandedCostSheetDB) -> Dict[str, Any]:
    body = dict(_body(row))
    if body.get("approved"):
        raise QuoteError(409, "This sheet is approved and frozen. A manager can reopen it with a reason.")
    return body


def update(sheet_id: int, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = _editable(row)
        items = _clean_items(data["items"]) if "items" in data else body["items"]
        _scrub(items, data.get("note") if "note" in data else body.get("note"))
        _check_origin_overrides(items, user)
        before_freight = None if row.freight is None else f"{row.freight:f}"
        calc = qs.compute(items, data["freight"] if "freight" in data else before_freight)
        changed_prices = bool(body.get("picks")) and (items != body["items"] or before_freight != calc["freight"])
        if changed_prices:
            body["picks"] = {}                                                  # a pick was made at other prices: it must be made again
        body["items"] = items
        if "note" in data:
            body["note"] = str(data.get("note") or "")[:500]
        body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": "edited" + ("; the picks were cleared because the prices changed" if changed_prices else "")}]
        row.freight = Decimal(calc["freight"]) if calc["freight"] is not None else None
        if "vendor_quote_ref" in data:
            row.vendor_quote_ref = str(data.get("vendor_quote_ref") or "")[:80] or None
        _save(row, body, calc)
        db.commit()
    audit_log(action="QUOTE_SHEET_EDITED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="cleared picks" if changed_prices else "")
    return view(sheet_id, user)


def version_of(body: Dict[str, Any]) -> str:
    """The sheet's version: the number of entries in its history plus the time of the last one. Every change adds an entry, so a stale copy never matches."""
    h = body.get("history") or []
    return f"{len(h)}:{(h[-1] or {}).get('at', '') if h else ''}"


_PATCH_FIELDS = ("weight", "freight_override", "freight_note", "quantity", "unit_cost", "description", "origin", "origin_note")
_PATCH_MONEY = ("weight", "freight_override", "freight_note", "unit_cost", "origin", "origin_note")


_item_lock = threading.RLock()


def patch_item(sheet_id: int, item: Any, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    with _item_lock:                                       # the version check and the write are one step: two edits made from the same version cannot both win
        return _patch_item(sheet_id, item, data, user)


def _patch_item(sheet_id: int, item: Any, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """Change ONE item of a draft sheet (weight, freight override and its note, quantity, unit cost, description, origin) and/or choose its markup (`markup`: {multiplier, price?, note?}).
    A `version` (from the last view of the sheet) is required: missing is a 428, stale a 409, so nobody overwrites someone else's edit. The same rules as editing the whole sheet apply
    (descriptions are scrubbed, an origin override needs a manager, an approved sheet is frozen); a person who may not see costs cannot change a cost figure; a markup is chosen only by an approver, and the
    price floors (not below cost unless an administrator writes a reason, never above three times the option) are enforced in pick()."""
    try:
        n = int(item)
    except (TypeError, ValueError):
        raise QuoteError(422, "Say which item (its number).")
    unknown = sorted(set(data) - set(_PATCH_FIELDS) - {"version", "markup"})
    if unknown:
        raise QuoteError(422, "These cannot be changed here: " + ", ".join(unknown[:6]) + ".")
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = _editable(row)
        if not 1 <= n <= len(body["items"]):
            raise QuoteError(404, "There is no such item on this sheet.")
        if str(data.get("version") or "").strip() == "":
            raise QuoteError(428, "Send the `version` of the sheet as you last saw it with your edit, so you never overwrite someone else's change.")
        if str(data["version"]) != version_of(body):
            raise QuoteError(409, "This sheet changed after you opened it. Refresh it and make your change again.")
    fields = {k: data[k] for k in _PATCH_FIELDS if k in data}
    long = [k for k, v in fields.items() if isinstance(v, str) and len(v) > 500]
    if long:
        raise QuoteError(422, f"The {long[0].replace('_', ' ')} is longer than 500 characters. Shorten it; nothing was saved.")
    if not fields and not data.get("markup"):
        raise QuoteError(422, "Send at least one thing to change.")
    if fields:
        if not qs.may_see(user) and any(k in _PATCH_MONEY for k in fields):
            raise QuoteError(403, "Only people who may see costs can change a cost, weight, freight or origin.")
        with SessionLocal() as db:
            items = [dict(x) for x in _body(_row(db, sheet_id))["items"]]
        for k, v in fields.items():
            items[n - 1][k] = None if v in (None, "") else v
        update(sheet_id, {"items": items}, user)
    if data.get("markup"):
        m = data["markup"]
        if not isinstance(m, dict):
            raise QuoteError(422, "markup is {multiplier, price?, note?}.")
        return pick(sheet_id, n, m.get("multiplier"), user, m.get("price"), m.get("note"))
    return view(sheet_id, user)


def confirm(sheet_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = _editable(row)
        items = []
        for it in body["items"]:
            if it.get("check") and not it.get("confirmed_by"):
                it = {**it, "confirmed_by": user.get("email"), "confirmed_at": _now()}
            items.append(it)
        body["items"] = items
        body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": "figures read from a document confirmed"}]
        _save(row, body)
        db.commit()
    audit_log(action="QUOTE_SHEET_CONFIRMED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="read figures checked against the document")
    return view(sheet_id, user)


def pick(sheet_id: int, item: Any, multiplier: Any, user: Dict[str, Any], price: Any = None, note: Any = None) -> Dict[str, Any]:
    if not qs.may_pick(user):
        raise QuoteError(403, "Only the people named as quote approvers (and administrators) choose a price.")
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = _editable(row)
        calc = qs.compute(body["items"], None if row.freight is None else f"{row.freight:f}")
        try:
            n = int(item)
        except (TypeError, ValueError):
            raise QuoteError(422, "Say which item (its number).")
        if multiplier in (None, ""):                                            # clearing a pick
            if not any(x["item"] == n for x in calc["items"]):
                raise QuoteError(404, "There is no such item on this sheet.")
            picks = dict(body.get("picks") or {})
            picks.pop(str(n), None)
            body["picks"] = picks
            body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": f"item {n}: pick cleared"}]
            _save(row, body)
            db.commit()
            audit_log(action="QUOTE_PRICE_CLEARED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"item {n}")
            return view(sheet_id, user)
        it = next((x for x in calc["items"] if x["item"] == n), None)
        if it is None:
            raise QuoteError(404, "There is no such item on this sheet.")
        if not it["firm"]:
            raise QuoteError(409, f"Item {n} has figures that are not known yet ({' and '.join(it['excludes'])}). Fill them in before a price is chosen.")
        src = body["items"][n - 1]
        if src.get("check") and not src.get("confirmed_by"):
            raise QuoteError(409, f"Item {n} was read from a document and needs a person to confirm it first.")
        try:
            m = Decimal(str(multiplier))
        except Exception:  # noqa: BLE001
            raise QuoteError(422, "Choose one of the price options.")
        opt = next((o for o in it["options"] if Decimal(o["multiplier"]) == m), None)
        if opt is None:
            raise QuoteError(422, "That is not one of the price options: " + ", ".join(o["multiplier"] for o in it["options"]) + ".")
        picks = dict(body.get("picks") or {})
        picks[str(n)] = {"multiplier": opt["multiplier"], "by": user.get("email"), "at": _now()}
        if price not in (None, ""):                                              # a person's final price for this item, with the reason (the owner's own sheet shows one)
            why = " ".join(str(note or "").split())
            if len(why) < 4:
                raise QuoteError(422, "Write a short note saying why this price is changed by hand.")
            from app.core.money import parse_amount

            try:
                p = qs._q(parse_amount(price, "price"))                                   # strict: 1,234.50 or 1234.50 only; "12,50" or "1,2" is never guessed (a decimal comma would be read as thousands)
            except ValueError as exc:
                raise QuoteError(422, str(exc))
            if not p.is_finite() or p <= 0 or p > Decimal(opt["price"]) * 3:
                raise QuoteError(422, "The price must be above zero and no more than three times the chosen option.")
            below_cost = p < Decimal(it["total_cost"])
            if below_cost:
                if str(user.get("role") or "").upper() != "ADMIN":
                    raise QuoteError(422, f"That price is below Allied's own total cost for this item ({it['total_cost']}). Only an administrator can set a price below cost, with a written reason.")
                if len(why) < 12:
                    raise QuoteError(422, "A price below cost needs a full written reason (at least a short sentence).")
            picks[str(n)]["override"] = {"price": f"{p:f}", "note": why[:200], **({"below_cost": True} if below_cost else {})}
        body["picks"] = picks
        body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": f"item {n}: option x{opt['multiplier']}" + (f", price set by hand to {picks[str(n)]['override']['price']} ({picks[str(n)]['override']['note']})" if "override" in picks[str(n)] else "")}]
        _save(row, body)
        db.commit()
    audit_log(action="QUOTE_PRICE_PICKED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"item {n} x{opt['multiplier']} = {picks[str(n)].get('override', {}).get('price') or opt['price']}" + (f" (price set by hand{', BELOW COST' if picks[str(n)]['override'].get('below_cost') else ''}: {picks[str(n)]['override']['note']})" if "override" in picks[str(n)] else ""))
    return view(sheet_id, user)


def approve(sheet_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    if not qs.may_pick(user):
        raise QuoteError(403, "Only the people named as quote approvers (and administrators) approve a quote sheet.")
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = _editable(row)
        calc = qs.compute(body["items"], None if row.freight is None else f"{row.freight:f}")
        if not calc["all_firm"]:
            raise QuoteError(409, "Some figures are not known yet (tariff or freight). Fill them in before approving.")
        unconfirmed = [i + 1 for i, s in enumerate(body["items"]) if s.get("check") and not s.get("confirmed_by")]
        if unconfirmed:
            raise QuoteError(409, "Items " + ", ".join(map(str, unconfirmed)) + " were read from a document and need a person to confirm them first.")
        missing = [it["item"] for it in calc["items"] if str(it["item"]) not in (body.get("picks") or {})]
        if missing:
            raise QuoteError(409, "Choose a price for every item first. Missing: item " + ", ".join(map(str, missing)) + ".")
        _scrub(body["items"], body.get("note"))
        from app.services.coordination import notify

        day = notify.today()
        body["approved"] = {"by": user.get("email"), "at": _now(), "date": day.isoformat(), "valid_until": (day + timedelta(days=max(1, int(getattr(settings, "QUOTE_VALID_DAYS", 30))))).isoformat(), "snapshot": calc}
        body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": "approved"}]
        _save(row, body, calc)
        db.commit()
    audit_log(action="QUOTE_SHEET_APPROVED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{len(calc['items'])} item(s)")
    return view(sheet_id, user)


def reopen(sheet_id: int, reason: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    if str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN"):
        raise QuoteError(403, "Only a manager or administrator reopens an approved sheet.")
    text = " ".join(str(reason or "").split())
    if len(text) < 8:
        raise QuoteError(422, "Write the reason (at least a short sentence).")
    with SessionLocal() as db:
        row = _row(db, sheet_id)
        body = dict(_body(row))
        if not body.get("approved"):
            raise QuoteError(409, "This sheet is not approved, so there is nothing to reopen.")
        body["approved"], body["picks"] = None, {}
        body["history"] = (body.get("history") or []) + [{"at": _now(), "by": user.get("email"), "what": "reopened: " + text[:200]}]
        _save(row, body)
        db.commit()
    audit_log(action="QUOTE_SHEET_REOPENED", resource_type="QUOTE_SHEET", resource_id=str(sheet_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=text[:200])
    return view(sheet_id, user)


def list_sheets(job_id: Any, rfq_id: Any, user: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    with SessionLocal() as db:
        q = db.query(LandedCostSheetDB).order_by(LandedCostSheetDB.id.desc())
        if job_id:
            q = q.filter(LandedCostSheetDB.job_id == int(job_id))
        if rfq_id:
            q = q.filter(LandedCostSheetDB.rfq_id == int(rfq_id))
        for row in q.limit(300).all():
            b = row.lines
            if not isinstance(b, dict) or b.get("kind") != KIND:
                continue
            see = qs.may_see(user)
            out.append({"id": row.id, "job_id": row.job_id, "rfq_id": row.rfq_id, "vendor_quote_ref": row.vendor_quote_ref, "status": "APPROVED" if b.get("approved") else "DRAFT", "items": len(b["items"]),
                        "created_by": row.created_by, "created_at": row.created_at.isoformat() if row.created_at else None, "total_cost": f"{row.landed_total:f}" if see and row.landed_total is not None else None})
    return out


def xlsx(sheet_id: int, user: Dict[str, Any]) -> bytes:
    if not qs.may_see(user):
        raise QuoteError(403, "The cost sheet is for approvers, managers and administrators.")
    from openpyxl import Workbook
    from openpyxl.styles import Font

    v = view(sheet_id, user)
    mult = [o["multiplier"] for o in (v["items"][0]["options"] if v["items"] else [])]
    wb = Workbook()
    ws = wb.active
    ws.title = "Quote sheet"
    ws.append(["Item", "Description", "Vendor", "Qty", "Unit cost", "Part cost", "Origin", "Tariff", "Freight share", "Tax", "TOTAL COST"] + [f"x{m}" for m in mult] + ["Picked", "Price"])
    for c in ws[1]:
        c.font = Font(bold=True)

    def num(x):
        return float(x) if x is not None else "unknown"

    for it in v["items"]:
        ws.append([it["item"], safe_text(it["description"]), safe_text(it["vendor"] or ""), float(it["quantity"]), num(it["unit_cost"]), num(it["part_cost"]), it["origin"] or "unknown", num(it["tariff"]),
                   num(it["freight_share"]), num(it["tax"]), num(it["total_cost"])] + [float(o["price"]) for o in it["options"]] + ["x" + it["picked"] if it["picked"] else "", float(it["picked_price"]) if it["picked_price"] else ""])
    t = v["totals"]
    ws.append([])
    ws.append(["", "TOTAL", "", "", "", num(t["part_cost"]), "", num(t["tariff"]), num(t["freight"]), num(t["tax"]), num(t["total_cost"])] + [float(o["price"]) for o in t["options"]])
    ws.append(["", f"Tax {v['tax_percent']}%, tariff {v['tariff_percent']}% on non-US vendors only. All amounts in USD."])
    ws.append(["", safe_text(v["reminder"])])
    if not v["all_firm"]:
        ws.append(["", "NOT FIRM: a tariff origin or the freight is not known (shown as unknown, not zero)."])
    for n in v["notes"]:
        ws.append(["", safe_text(n)])
    ws.append(["", f"Status: {v['status']}" + (f", approved by {v['approved_by']}" if v["approved_by"] else "")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
