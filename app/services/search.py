"""One search box for everything: orders, RFQs, vendor jobs, shipments, monday board rows, comments and people.

monday's own complaint list includes "too many boards, hard to find anything": here a single search looks across all of them
(the app's own copy, so it is instant and reads nothing from monday). Results are grouped by kind, each with where to open it.
Matching ignores case (and accents for names); the search words must all appear in the item (any order).
"""

import re
from typing import Any, Dict, List

from sqlalchemy import func, or_

from app.core.database import SessionLocal
from app.models.db_models import ItemFileDB, ItemUpdateDB, JobDB, OrderDB, RfqDB, ShipmentDB, VendorJobDB

PER_KIND = 8


def _terms(q: str) -> List[str]:
    return [t for t in re.split(r"\s+", (q or "").strip().casefold()) if t][:6]


def _like(col: Any, term: str):
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return func.lower(func.coalesce(col, "")).like(f"%{escaped}%", escape="\\")


def _all_terms(cols: List[Any], terms: List[str]):
    """Every word must appear in at least one of the columns."""
    return [or_(*[_like(c, t) for c in cols]) for t in terms]


def item_link(item_type: str, ref: str) -> str:
    """The screen address of one record, so a result opens the record itself and not just the list it lives in."""
    from urllib.parse import quote

    r = quote(str(ref), safe="")
    return {"order": f"/orders?order={r}", "rfq": f"/rfqs?id={r}", "vendor_job": f"/vendors?job={r}", "shipment": f"/shipments?id={r}",
            "milestone": f"/projects?milestone={r}", "job": f"/jobs/{r}"}.get(item_type, "")


def _po_label(num: Any) -> str:
    s = str(num or "").strip()
    if not s:
        return "PO (draft)"
    return s if re.match(r"^po[\s\-:#]", s, re.IGNORECASE) else f"PO {s}"


def _fuzzy_word_match(hay: str, term: str) -> bool:
    """Substring match first; if not found and term is 4+ chars, allow a 1-edit typo (insert/delete/sub/swap)."""
    if term in hay:
        return True
    if len(term) < 4:
        return False
    for word in re.findall(r"[a-z0-9]+", hay):
        if abs(len(word) - len(term)) > 1:
            continue
        # Quick edit distance <= 1 (including adjacent transposition)
        if len(word) == len(term):
            diffs = [i for i in range(len(term)) if word[i] != term[i]]
            if len(diffs) <= 1:
                return True
            if len(diffs) == 2 and diffs[1] == diffs[0] + 1 and word[diffs[0]] == term[diffs[1]] and word[diffs[1]] == term[diffs[0]]:
                return True
        else:
            short, long_ = (word, term) if len(word) < len(term) else (term, word)
            i = j = 0
            skipped = False
            while i < len(short) and j < len(long_):
                if short[i] == long_[j]:
                    i += 1
                    j += 1
                elif not skipped:
                    skipped = True
                    j += 1
                else:
                    break
            else:
                return True
    return False


def _terms_match(hay: str, terms: List[str]) -> bool:
    return all(_fuzzy_word_match(hay, t) for t in terms)


def _status_of_job(job_id: Any, staff: bool) -> Dict[str, Any]:
    from app.services import leader_pages

    return leader_pages.job_status_fields(job_id, staff)


def _status_of(q: Any, kind: str, key: str, value: Any) -> Dict[str, Any]:
    """status_word, stage, who_has_it and next_date for an order or purchase order hit, from the same lookup /status/customer uses (no prices)."""
    from app.services import leader_pages

    try:
        for m in leader_pages.status_lookup(str(q), 5)["matches"]:
            if m.get("kind") == kind and str(m.get(key) or "") == str(value or ""):
                return {k: m.get(k) for k in ("status_word", "stage", "who_has_it", "next_date")}
    except Exception:  # noqa: BLE001 - a hit is still useful without them
        pass
    return {"status_word": None, "stage": None, "who_has_it": None, "next_date": None}


def _hit(kind: str, title: str, sub: str, ref: str, link: str) -> Dict[str, Any]:
    return {"type": kind, "title": title[:140], "sub": sub[:160], "ref": ref, "link": link}


def _clean(text: str, manager: bool) -> str:
    """Amounts are for managers: anyone else gets them taken out of snippets (comments, mail summaries, file names)."""
    if manager:
        return text
    from app.services import my_day

    return str(my_day._no_money(text))


def search(q: str, limit: int = PER_KIND, staff: bool = True, manager: bool = False) -> Dict[str, Any]:
    terms = _terms(q)
    if not terms or sum(len(t) for t in terms) < 2:
        return {"query": q, "total": 0, "groups": []}
    groups: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        rows = db.query(JobDB).filter(*_all_terms([JobDB.ref, JobDB.title, JobDB.customer], terms)).order_by(JobDB.id.desc()).limit(limit).all()
        groups.append({"type": "job", "label": "Jobs", "hits": [        # a job's own sales order number is internal and is not searched or shown here
            {**_hit("job", f"{j.ref} · {j.title or j.customer or ''}", f"{j.customer or 'no customer'}", j.ref, item_link("job", j.ref)), **_status_of_job(j.id, staff)} for j in rows]})
        order_cols = ([OrderDB.customer_po_number, OrderDB.sales_order_number, OrderDB.customer_name, OrderDB.shipping_address, OrderDB.internal_notes] if staff
                      else [OrderDB.customer_po_number, OrderDB.customer_name])                 # a viewer searches only what they are shown: the customer and their PO
        rows = db.query(OrderDB).filter(*_all_terms(order_cols, terms)).order_by(OrderDB.created_at.desc()).limit(limit).all()
        groups.append({"type": "order", "label": "Orders", "hits": [
            {**_hit("order", f"{_po_label(o.customer_po_number)} · {o.customer_name}", (f"{o.status} · {o.currency} {o.total_revenue}" if manager else f"{o.status}"),
                    o.sales_order_number if staff else str(o.customer_po_number or ""), item_link("order", o.sales_order_number) if staff else "/orders"),      # the internal sales order number is staff-only
             **_status_of(o.sales_order_number, "order", "sales_order_number", o.sales_order_number)}
            for o in rows]})
        if staff:                                                                      # a sales order number the app shows ANYWHERE: typed on a job, on a Sage invoice (the money-owed rows), or an open Sage sales order; whole or part; no money; deduped against order records
            from app.models.db_models import SageInvoiceDB, SageOpenOrderDB

            so_terms = [re.sub(r"^so[-#:]?", "", t) for t in terms if t not in ("so", "so#", "so-", "so:")]
            so_terms = [t for t in so_terms if t]
            found: Dict[str, Dict[str, Any]] = {}
            if so_terms:
                seen = {str(o.sales_order_number) for o in rows}
                for j in db.query(JobDB).filter(JobDB.sales_order_number.isnot(None), *_all_terms([JobDB.sales_order_number], so_terms)).order_by(JobDB.id.desc()).limit(limit):
                    found.setdefault(re.sub(r"[^a-z0-9]", "", re.sub(r"^so[-#: ]*", "", str(j.sales_order_number).casefold())), {"customer": j.customer or j.title or "", "sub": f"job {j.ref}", "job": j.ref})
                for i in db.query(SageInvoiceDB).filter(SageInvoiceDB.sales_order.isnot(None), *_all_terms([SageInvoiceDB.sales_order], so_terms)).order_by(SageInvoiceDB.id.desc()).limit(limit):
                    found.setdefault(str(i.sales_order), {"customer": i.customer_name or "", "sub": f"invoice {i.invoice_number}", "job": None})
                for o in db.query(SageOpenOrderDB).filter(SageOpenOrderDB.kind == "SO", *_all_terms([SageOpenOrderDB.number], so_terms)).order_by(SageOpenOrderDB.id.desc()).limit(limit):
                    found.setdefault(str(o.number), {"customer": o.party_name or "", "sub": "open in Sage", "job": None})
                have = {str(x[0]) for x in db.query(OrderDB.sales_order_number).filter(OrderDB.sales_order_number.in_(list(found) or [""]))}
                groups.append({"type": "sales_order", "label": "Sales orders", "hits": [
                    _hit("sales_order", f"SO {n} · {v['customer']}", v["sub"], n, item_link("order", n) if n in have else (item_link("job", v["job"]) if v["job"] else f"/orders?kind=so&ref={n}"))
                    for n, v in list(found.items())[:limit] if n not in seen]})
        rfq_cols = [RfqDB.number, RfqDB.customer, RfqDB.subject, RfqDB.summary, RfqDB.vendor, RfqDB.contact_email] if staff else [RfqDB.number, RfqDB.customer, RfqDB.subject]      # a viewer cannot probe the vendor or the summary
        rows = db.query(RfqDB).filter(*_all_terms(rfq_cols, terms)).order_by(RfqDB.received_at.desc()).limit(limit).all()
        groups.append({"type": "rfq", "label": "RFQs", "hits": [
            _hit("rfq", f"{r.number} · {r.customer or r.subject}", f"{r.status} · {r.subject}", r.number, item_link("rfq", str(r.id))) for r in rows]})
        rows = db.query(VendorJobDB).filter(*_all_terms([VendorJobDB.vendor, VendorJobDB.po_number, VendorJobDB.description, VendorJobDB.status], terms)
                                            ).order_by(VendorJobDB.id.desc()).limit(limit).all()
        groups.append({"type": "vendor_job", "label": "Vendor jobs", "hits": [] if not staff else [
            _hit("vendor_job", f"{j.vendor} · {_po_label(j.po_number) if j.po_number else 'PO -'}", f"{j.status or ''} · {j.description}", str(j.id), item_link("vendor_job", str(j.id))) for j in rows]})
        if staff:                                                                          # purchase orders to vendors: by PO number, vendor name or job reference (staff only; no amounts here)
            from app.models.db_models import PurchaseOrderDB
            from app.services.coordination import purchase_orders

            po_rows = [p for p in db.query(PurchaseOrderDB).order_by(PurchaseOrderDB.id.desc()).limit(500)]
            job_ref = {j.id: j.ref for j in db.query(JobDB.id, JobDB.ref).filter(JobDB.id.in_([p.job_id for p in po_rows if p.job_id] or [-1]))}
            hay = lambda p: " ".join(str(x or "") for x in (p.po_number, p.vendor, job_ref.get(p.job_id))).casefold()      # noqa: E731
            hits_po = [p for p in po_rows if _terms_match(hay(p), terms)][:limit]
            groups.append({"type": "po", "label": "Purchase orders", "hits": [
                {**_hit("po", f"{_po_label(p.po_number)} · {p.vendor}", f"{str(p.status).lower().replace('_', ' ')}" + (f" · job {job_ref[p.job_id]}" if p.job_id in job_ref else ""), str(p.id), purchase_orders.po_link(p.id, p.po_number, known=True)),
                 **_status_of(p.po_number, "purchase order", "po_number", p.po_number)}
                for p in hits_po]})
        ship_cols = ([ShipmentDB.reference, ShipmentDB.container_no, ShipmentDB.awb, ShipmentDB.forwarder, ShipmentDB.carrier, ShipmentDB.origin, ShipmentDB.destination] if staff
                     else [ShipmentDB.reference, ShipmentDB.container_no, ShipmentDB.awb])         # a viewer is not shown (or let search by) where goods come from or who carries them
        rows = db.query(ShipmentDB).filter(*_all_terms(ship_cols, terms)).order_by(ShipmentDB.created_at.desc()).limit(limit).all()
        groups.append({"type": "shipment", "label": "Shipments", "hits": [
            _hit("shipment", f"{s.reference or s.container_no or s.awb or s.id}", (f"{s.status} · {s.origin or ''} to {s.destination or ''}" if staff else f"{s.status}"), str(s.id), item_link("shipment", str(s.id)))
            for s in rows]})
        rows = db.query(ItemUpdateDB).filter(ItemUpdateDB.deleted_at.is_(None), *_all_terms([ItemUpdateDB.body], terms)
                                             ).order_by(ItemUpdateDB.created_at.desc()).limit(limit).all()
        groups.append({"type": "comment", "label": "Comments", "hits": [] if not staff else [
            _hit("comment", _clean(c.body.replace("\n", " "), manager),f"{c.author_name or c.author_email} on {c.item_type} {c.item_ref}", f"{c.item_type}:{c.item_ref}", item_link(c.item_type, c.item_ref))
            for c in rows]})
    with SessionLocal() as db:
        rows = db.query(ItemFileDB).filter(ItemFileDB.deleted_at.is_(None), *_all_terms([ItemFileDB.filename], terms)).order_by(ItemFileDB.id.desc()).limit(limit).all() if staff else []      # file names carry vendors and prices: staff only
        groups.append({"type": "file", "label": "Files", "hits": [
            _hit("file", _clean(f.filename, manager), f"{f.item_type} {f.item_ref} · {f.uploaded_by}", str(f.id), f"/api/v1/files/{f.id}/download") for f in rows]})
    _jobs_by_monday_name(groups, terms, limit)
    groups.append(_board_rows(terms, limit, manager))
    if staff:
        groups.append(_pending_rows(terms, limit))                                   # staff only, and by the row's name: its cells (a cost, a customer) are not searched
    groups.append(_people(terms, limit))
    if staff:                                                                         # customers, parts and mail are for staff only (no prices, no message bodies, only a short snippet)
        for fn in (_customers, _parts, _mail):
            try:
                g = fn(terms, limit)
                if not manager:
                    for h in g["hits"]:
                        h["sub"] = _clean(str(h.get("sub") or ""), False)
                        h["title"] = _clean(str(h.get("title") or ""), False)
                groups.append(g)
            except Exception:  # noqa: BLE001 - the rest of the search still answers
                continue
    groups = [g for g in groups if g["hits"]]
    for g in groups:                                                                  # every hit says in plain words where it is
        for h in g["hits"]:
            h.setdefault("where", _where(g, h))
            h.setdefault("kind", h["type"])                                           # the same hit, named for the search box: kind, label, link, snippet
            h.setdefault("label", h["title"])
            h.setdefault("snippet", h.get("sub", ""))
    return {"query": q, "total": sum(len(g["hits"]) for g in groups), "groups": groups}


_WHERE = {"job": "Job, on the Jobs board", "order": "Sales order, under Orders", "rfq": "Quote request, under Orders", "vendor_job": "Vendor order", "po": "Purchase order to a vendor", "shipment": "Shipment",
          "file": "A file on an item", "customer": "A customer, under Contacts", "part": "A part on the master parts list", "mail": "An email in the mailbox log", "person": "A person in Contacts", "pending_row": "A new row waiting to be pushed to monday"}


def _where(group: Dict[str, Any], hit: Dict[str, Any]) -> str:
    t = hit["type"]
    if t == "board_item":
        return f"A row on the board {hit['sub'].split(' · ')[0]}" if hit.get("sub") else "A row on a board"
    if t == "comment":
        return f"A comment ({hit['sub']})"
    return _WHERE.get(t, group.get("label") or t)


def _jobs_by_monday_name(groups: List[Dict[str, Any]], terms: List[str], limit: int) -> None:
    """A job is also found by the name of the monday item it is linked to (or seems to be): a person types what the board shows."""
    from app.services import jobs_board

    job_group = next((g for g in groups if g["type"] == "job"), None)
    if job_group is None:
        return
    have = {h["ref"] for h in job_group["hits"]}
    try:
        for r in jobs_board.rows():
            name = str(r.get("monday_item_name") or "")
            if r.get("job") and r["id"] not in have and name and all(t in name.casefold() for t in terms) and len(job_group["hits"]) < limit:
                job_group["hits"].append({**_hit("job", f"{r['id']} · {r['name']}", f"on monday as '{name}'" + (" (suggested link)" if r.get("link_state") == "suggested" else ""), r["id"], item_link("job", r["id"])),
                                          "where": "Job, found by its monday item's name"})
    except Exception:  # noqa: BLE001 - the rest of the search still answers
        return


def _pending_rows(terms: List[str], limit: int) -> Dict[str, Any]:
    """New rows made on a board and not pushed yet: by name or any cell. They are rows like any other, so they are found like any other."""
    from app.models.db_models import MondayChangeDB
    from app.services import monday_push
    from app.services.coordination import boards

    hits: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        for r in db.query(MondayChangeDB).filter(MondayChangeDB.status == "STAGED", MondayChangeDB.kind == "create_item").order_by(MondayChangeDB.id.desc()).limit(500):
            pl = r.payload or {}
            hay = str(pl.get("item_name") or "").casefold()
            if all(t in hay for t in terms):
                b = boards._mirror.get(str(r.board_id)) or {}
                g = next((x["title"] for x in b.get("groups", []) if x["id"] == pl.get("group_id")), "")
                hits.append({**_hit("pending_row", str(pl.get("item_name") or "(no name)"), f"New row on {b.get('name') or r.board_id}" + (f" · {g}" if g else "") + " · waiting to be pushed", f"new:{r.id}",
                                    f"/boards?board={r.board_id}&item=new:{r.id}"), "where": f"A new row on {b.get('name') or 'a board'}, not pushed to monday yet"})
                if len(hits) >= limit:
                    break
    return {"type": "pending_row", "label": "New rows waiting for monday", "hits": hits}


def _board_rows(terms: List[str], limit: int, cells: bool = False) -> Dict[str, Any]:
    """Rows of the monday boards the app has read (its own copy): by name for everyone; any column's text too only for a manager (a cost cell is a price: nobody else can search by it)."""
    from app.services.coordination import boards

    hits: List[Dict[str, Any]] = []
    with boards._lock:
        mirrors = list(boards._mirror.values())
    for b in mirrors:
        for it in b.get("items", []):
            hay = " ".join([str(it.get("name") or "")] + ([str(v) for v in (it.get("values") or {}).values() if v] if cells else [])).casefold()
            if _terms_match(hay, terms):
                hits.append(_hit("board_item", str(it.get("name") or "(no name)"), f"{b.get('name')} · {it.get('group_title') or ''}".strip(" ·"),
                                 str(it.get("id")), f"/boards?board={b.get('board_id')}&item={it.get('id')}"))
                if len(hits) >= limit * 2:
                    return {"type": "board_item", "label": "Board items", "hits": hits}
    return {"type": "board_item", "label": "Board items", "hits": hits}


def _customers(terms: List[str], limit: int) -> Dict[str, Any]:
    """Customers on the master list, by name, email or contact; each opens its company page."""
    from app.services import contacts

    hits: List[Dict[str, Any]] = []
    for r in contacts.listing("customer", limit=1000)["items"]:
        hay = " ".join(str(r.get(k) or "") for k in ("name", "ref", "email", "contact")).casefold()
        if _terms_match(hay, terms):
            hits.append(_hit("customer", str(r.get("name") or r.get("ref")), " · ".join(x for x in (str(r.get("email") or ""), f"{r.get('open_orders', 0)} open order(s)") if x), f"customer:{r.get('ref')}", f"/contacts/customer:{r.get('ref')}"))
            if len(hits) >= limit:
                break
    return {"type": "customer", "label": "Customers", "hits": hits}


def _parts(terms: List[str], limit: int) -> Dict[str, Any]:
    """Parts on the master items list, by id or description. No prices."""
    from app.core.container import get_entity_matcher

    hits: List[Dict[str, Any]] = []
    for item_id, rec in list(get_entity_matcher().items_cache.items()):
        hay = f"{item_id} {rec.get('description') or rec.get('item_description') or ''}".casefold()
        if all(t in hay for t in terms):
            desc = str(rec.get("description") or rec.get("item_description") or "")
            hits.append(_hit("part", f"{item_id} · {desc}" if desc else str(item_id), "master parts list", str(item_id), f"/orders?q={item_id}"))
            if len(hits) >= limit:
                break
    return {"type": "part", "label": "Parts", "hits": hits}


def _mail(terms: List[str], limit: int) -> Dict[str, Any]:
    """Emails the mailbox reader logged, by subject, sender or its short summary. Only a short snippet is shown, never the body."""
    from app.models.db_models import MailLogDB

    with SessionLocal() as db:
        rows = db.query(MailLogDB).filter(*_all_terms([MailLogDB.subject, MailLogDB.sender, MailLogDB.sender_name, MailLogDB.summary], terms)).order_by(MailLogDB.id.desc()).limit(limit).all()
        hits = [_hit("mail", m.subject or "(no subject)", " · ".join(x for x in (m.sender_name or m.sender, (m.summary or "").replace("\n", " ")[:100]) if x), str(m.id), f"/inbox?mail={m.id}") for m in rows]
    return {"type": "mail", "label": "Mail", "hits": hits}


def _people(terms: List[str], limit: int) -> Dict[str, Any]:
    from app.services.coordination import updates

    hits = []
    for p in updates.people():
        hay = f"{updates.fold(p['name'])} {p['email']}"
        if all(updates.fold(t) in hay for t in terms):
            hits.append(_hit("person", p["name"], p["email"], p["email"], ""))
            if len(hits) >= limit:
                break
    return {"type": "person", "label": "People", "hits": hits}
