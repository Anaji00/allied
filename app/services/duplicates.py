"""Duplicate check for adds: "Looks like X: use it?". Candidates only; nothing is merged or changed. Reuses what already exists: the master vendor suggester, the contacts lists (customers and vendors),
the customer alias table, the lead dedupe and the RFQ and PO tables. No money in any answer."""
import difflib
import re
from typing import Any, Dict, List

from app.core.database import SessionLocal

KINDS = ("customer", "vendor", "contact", "lead", "rfq", "po")
MIN_SCORE = 0.6


class DuplicateError(ValueError):
    pass


def _norm(v: Any) -> str:
    from app.services.coordination import jobs

    return jobs.norm_name(str(v or ""))


def _digits(v: Any) -> str:
    d = re.sub(r"\D", "", str(v or ""))
    return d[-10:] if len(d) >= 7 else ""


def _domain(email: Any) -> str:
    from app.services import accounts

    e = str(email or "").strip().lower()
    d = e.rsplit("@", 1)[-1] if "@" in e else ""
    return "" if (not d or d in accounts.FREE_MAIL or accounts.FREE_MAIL_FAMILIES.match(d)) else d


def _cand(cid: Any, label: str, why: str, score: float, link: str) -> Dict[str, Any]:
    return {"id": str(cid), "label": label, "why": why, "score": round(float(score), 2), "link": link}


def _best(found: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    keep: Dict[str, Dict[str, Any]] = {}
    for c in found:
        k = c["id"]
        if k not in keep or c["score"] > keep[k]["score"]:
            keep[k] = c
    return sorted(keep.values(), key=lambda c: (-c["score"], c["label"]))[:limit]


def _names(kind: str, f: Dict[str, Any], rows: List[Dict[str, Any]], link: str) -> List[Dict[str, Any]]:
    name, email, phone = _norm(f.get("name")), str(f.get("email") or ""), _digits(f.get("phone"))
    dom = _domain(email)
    out = []
    for r in rows:
        got = _norm(r.get("name"))
        label, ref = r.get("name") or r["ref"], r["ref"]
        url = link.format(kind=kind, ref=ref)
        if name and got == name:
            out.append(_cand(ref, label, "same name", 1.0, url))
        elif name and got:
            ratio = difflib.SequenceMatcher(None, name, got).ratio()
            if ratio >= 0.8:
                out.append(_cand(ref, label, "close spelling", ratio, url))
            elif name.split()[0] == got.split()[0] and len(name.split()[0]) >= 4:
                out.append(_cand(ref, label, "same first word", max(0.65, ratio), url))
        if dom and _domain(r.get("email")) == dom:
            out.append(_cand(ref, label, "same email domain", 0.9, url))
        if phone and _digits(r.get("phone")) == phone:
            out.append(_cand(ref, label, "same phone number", 0.9, url))
    return out


def check(kind: str, fields: Dict[str, Any], limit: int = 5) -> Dict[str, Any]:
    kind = str(kind or "").strip().lower()
    if kind not in KINDS:
        raise DuplicateError(f"The kind must be one of: {', '.join(KINDS)}.")
    f = {k: v for k, v in (fields or {}).items() if isinstance(v, (str, int, float)) and str(v).strip()}
    if not f:
        raise DuplicateError("Give at least one thing to check (a name, an email, a phone number or a PO number).")
    found: List[Dict[str, Any]] = []
    if kind == "customer":
        from app.models.db_models import CustomerAliasDB
        from app.services import contacts

        found += _names("customer", f, contacts._customers(), "/contacts?kind={kind}&ref={ref}")
        want = _norm(f.get("name"))
        if want:
            with SessionLocal() as db:
                for a in db.query(CustomerAliasDB):
                    if _norm(a.alias) == want or _norm(a.canonical) == want:
                        found.append(_cand(a.canonical, a.canonical, f"known as \"{a.alias}\"", 0.95, f"/contacts?kind=customer&ref={a.canonical}"))
    elif kind == "vendor":
        from app.services import contacts, master_vendors

        for s in master_vendors.suggest(f.get("name") or f.get("email") or "", limit):
            found.append(_cand(s["vendor_id"], s["vendor_name"], s["reason"], {"same name": 1.0, "same email domain": 0.95, "same first word": 0.75, "close spelling": 0.8}.get(s["reason"], 0.7),
                               f"/contacts?kind=vendor&ref={s['vendor_id']}"))
        found += _names("vendor", f, contacts._vendors(), "/contacts?kind={kind}&ref={ref}")
    elif kind == "contact":
        from app.models.db_models import LeadContactDB, VendorContactDB

        name, email, phone = _norm(f.get("name")), str(f.get("email") or "").strip().lower(), _digits(f.get("phone"))
        with SessionLocal() as db:
            for c in db.query(VendorContactDB):
                if email and (c.email or "").strip().lower() == email:
                    found.append(_cand(f"vendor-contact:{c.id}", c.name, "same email address", 1.0, "/contacts?kind=vendor"))
                elif phone and _digits(c.phone) == phone:
                    found.append(_cand(f"vendor-contact:{c.id}", c.name, "same phone number", 0.9, "/contacts?kind=vendor"))
                elif name and _norm(c.name) == name and (not f.get("company") or _norm(c.company) == _norm(f.get("company"))):
                    found.append(_cand(f"vendor-contact:{c.id}", c.name, "same name" + (" at the same company" if f.get("company") else ""), 0.85, "/contacts?kind=vendor"))
            for c in db.query(LeadContactDB):
                if email and (c.email or "").strip().lower() == email:
                    found.append(_cand(f"lead-contact:{c.id}", c.name, "same email address (a lead)", 1.0, "/leads"))
                elif phone and _digits(c.phone) == phone:
                    found.append(_cand(f"lead-contact:{c.id}", c.name, "same phone number (a lead)", 0.9, "/leads"))
    elif kind == "lead":
        from app.models.db_models import LeadAccountDB
        from app.services import leads

        with SessionLocal() as db:
            hit = leads._find_duplicate(db, str(f.get("company") or ""), str(f.get("name") or ""), str(f.get("email") or ""), "")
            if hit is not None:
                acct = db.get(LeadAccountDB, hit.account_id) if hit.account_id else None
                found.append(_cand(hit.id, (acct.company if acct else None) or f"Lead {hit.id}", "same email, or same company and name", 1.0, f"/leads?lead={hit.id}"))
            comp = _norm(f.get("company"))
            if comp:
                for a in db.query(LeadAccountDB):
                    if _norm(a.company) == comp:
                        found.append(_cand(f"account:{a.id}", a.company, "a lead account with the same company name", 0.8, "/leads"))
    elif kind == "rfq":
        from app.models.db_models import RfqDB

        email, cust, subj = str(f.get("contact_email") or f.get("email") or "").strip().lower(), _norm(f.get("customer")), re.sub(r"\W+", " ", str(f.get("subject") or "").lower()).strip()
        with SessionLocal() as db:
            for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None), RfqDB.closed_at.is_(None)).order_by(RfqDB.id.desc()).limit(400):
                same_who = (email and (r.contact_email or "").strip().lower() == email) or (cust and _norm(r.customer) == cust)
                if not same_who:
                    continue
                ratio = difflib.SequenceMatcher(None, subj, re.sub(r"\W+", " ", (r.subject or "").lower()).strip()).ratio() if subj else 0.5
                if ratio >= 0.7 or not subj:
                    found.append(_cand(r.number, f"{r.number} {r.subject or ''}".strip(), "an open request from the same customer" + (" with a very similar subject" if subj and ratio >= 0.7 else ""),
                                       0.6 + 0.4 * ratio, f"/orders?kind=rfq&ref={r.number}"))
    elif kind == "po":
        from app.models.db_models import JobDB, PurchaseOrderDB
        from app.services.coordination import purchase_orders

        number, vendor = str(f.get("po_number") or "").strip(), _norm(f.get("vendor"))
        with SessionLocal() as db:
            jobs = {j.id: j.ref for j in db.query(JobDB.id, JobDB.ref)}
            for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.cancelled_at.is_(None)).order_by(PurchaseOrderDB.id.desc()).limit(1000):
                if number and (p.po_number or "").strip().casefold() == number.casefold():
                    found.append(_cand(p.id, f"PO {p.po_number} to {p.vendor}", "the same PO number", 1.0, purchase_orders.po_link(p.id, p.po_number, known=True)))
                elif vendor and f.get("job") and jobs.get(p.job_id) == str(f["job"]) and _norm(p.vendor) == vendor:
                    found.append(_cand(p.id, f"PO {p.po_number or 'draft'} to {p.vendor}", "this job already has a purchase order to this vendor", 0.9, purchase_orders.po_link(p.id, p.po_number, known=True)))
    cands = [c for c in _best(found, limit) if c["score"] >= MIN_SCORE]
    return {"kind": kind, "count": len(cands), "candidates": cands, "merged": False,
            "message": ("Looks like " + cands[0]["label"] + ": use it?") if cands else "Nothing like this is on file."}
