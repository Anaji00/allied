"""Customer name suggestions for "Log a quote request" (and anywhere a customer is typed), and promoting a request-only customer to a company in Contacts.
Suggestions come from every place a customer name lives: the customer list (accounts), the aliases, quote requests and jobs, so a customer that exists only on a quote request is still found and a
duplicate is not made. Read only; promoting is a manager's, with a preview and a version, and uses the same audited customer-list import as every other customer edit."""
import difflib
import hashlib
import re
from typing import Any, Dict, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal



class CustomerError(ValueError):
    pass


def _norm(v: Any) -> str:
    from app.services.coordination import jobs

    return jobs.norm_name(str(v or ""))


def _score(q: str, name: str) -> float:
    n = _norm(name)
    if not q or not n:
        return 0.0
    if n == q:
        return 1.0
    if n.startswith(q):
        return 0.95
    if q in n:
        return 0.85
    ratio = difflib.SequenceMatcher(None, q, n).ratio()
    return ratio if ratio >= 0.8 else 0.0


def suggest(q: Any, limit: int = 8) -> Dict[str, Any]:
    from app.models.db_models import CustomerAliasDB, JobDB, RfqDB
    from app.services import contacts

    text = " ".join(str(q or "").split())[:100]
    key = _norm(text)
    if len(key) < 2:
        return {"q": text, "count": 0, "items": []}
    found: Dict[str, Dict[str, Any]] = {}

    def add(name: str, source: str, score: float, **extra: Any) -> None:
        k = _norm(name)
        row = found.setdefault(k, {"id": None, "name": name, "source": source, "sources": [], "in_accounts": False, "requests": 0, "jobs": 0, "email": None, "score": 0.0})
        if source not in row["sources"]:
            row["sources"].append(source)
        row["score"] = max(row["score"], score)
        if source == "account":
            row.update(id=extra["id"], name=name, source="account", in_accounts=True, email=extra.get("email") or row["email"])
        else:
            row["id"] = row["id"] or f"{source}:{name}"
            row["email"] = row["email"] or extra.get("email")
            if source == "quote_request":
                row["requests"] += 1
            if source == "job":
                row["jobs"] += 1

    for c in contacts._customers():
        s = _score(key, c["name"])
        if s:
            add(c["name"], "account", s, id=f"customer:{c['ref']}", email=c.get("quote_email") or c.get("email"))
    with SessionLocal() as db:
        for a in db.query(CustomerAliasDB):
            s = max(_score(key, a.alias), _score(key, a.canonical))
            if s and _norm(a.canonical) in found:
                found[_norm(a.canonical)]["score"] = max(found[_norm(a.canonical)]["score"], s)
                found[_norm(a.canonical)].setdefault("known_as", a.alias)
        for name, email in db.query(RfqDB.customer, RfqDB.contact_email).filter(RfqDB.retired_at.is_(None)).order_by(RfqDB.id.desc()).limit(2000):
            s = _score(key, name or "")
            if s and (name or "").strip():
                add(name.strip(), "quote_request", s, email=email)
        for (name,) in db.query(JobDB.customer).order_by(JobDB.id.desc()).limit(2000):
            s = _score(key, name or "")
            if s and (name or "").strip():
                add(name.strip(), "job", s)
    items = sorted(found.values(), key=lambda r: (-r["score"], not r["in_accounts"], r["name"].casefold()))[:max(1, min(int(limit or 8), 20))]
    for r in items:
        r["score"] = round(r["score"], 2)
        r["link"] = f"/accounts/{r['id']}" if r["in_accounts"] else None
        if not r["in_accounts"]:
            r["add_to_contacts"] = {"label": f"Add {r['name']} to Contacts", "method": "POST", "path": "/api/v1/customers/promote", "body": {"name": r["name"], "email": r["email"] or ""}, "role": "MANAGER"}
    return {"q": text, "count": len(items), "items": items}


def _version(name: str, email: str) -> str:
    return hashlib.sha1(f"{_norm(name)}|{email.strip().lower()}".encode()).hexdigest()[:12]


def promote(name: Any, email: Any, user: Dict[str, Any], confirm: bool = False, version: Optional[str] = None) -> Dict[str, Any]:
    """Make a customer that so far exists only on quote requests or jobs a company in the customer list. A manager; preview first, then confirm with the version."""
    import csv
    import io

    from app.core.container import get_entity_matcher
    from app.services.csv_import_service import csv_import_service

    if str(user.get("role") or "").upper() not in ("MANAGER", "ADMIN"):
        from app.services.vendor_list_add import who_can_add

        raise PermissionError(f"Only a manager can add a customer to Contacts. Ask {who_can_add()}.")
    from app.services import contact_book, master_vendors

    n = contact_book.clean_name(name, "the customer's name", CustomerError)
    e = str(email or "").strip()
    if e and not contact_book.valid_address(e):
        raise CustomerError("Give one plain email address, or leave it blank.")
    if master_vendors.is_internal({"vendor_name": n, "email": e}):
        raise CustomerError("That is Allied's own name or address, not a customer.")
    if contact_book.is_vendor_name(n):
        raise CustomerError(f"{n} is a vendor, not a customer. A customer is never made from a vendor's name.")
    if e and contact_book.mailbox(e) in contact_book.vendor_addresses():
        raise CustomerError("That address belongs to a vendor, so it cannot be a customer's address.")
    near = [c for c in suggest(n, 5)["items"] if c["in_accounts"]]
    same = [c for c in near if _norm(c["name"]) == _norm(n)]
    if same:
        raise CustomerError(f"{same[0]['name']} is already in Contacts. Use it instead of adding it again.")
    ver = _version(n, e)
    if not confirm:
        return {"added": False, "name": n, "email": e, "version": ver, "similar": near,
                "message": "A similar customer is already in Contacts: pick it, or confirm to add this one as a new customer." if near else "This adds the customer to Contacts. Nothing is sent.",
                "confirm": {"label": f"Add {n} to Contacts", "method": "POST", "path": "/api/v1/customers/promote", "body": {"name": n, "email": e, "confirm": True, "version": ver}}}
    if version != ver:
        raise CustomerError("The name or address changed since you looked. Look again, then confirm.")
    taken = set(get_entity_matcher().customers_cache.keys())
    base = "REQ-" + (re.sub(r"[^A-Z0-9]", "", n.upper())[:10] or "CUSTOMER")
    ref, k = base, 2
    while ref in taken:
        ref = f"{base}{k}"
        k += 1
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["customer_id", "customer_name", "email", "contact_name"])
    w.writerow([ref, n, e, ""])
    res = csv_import_service.import_csv(buf.getvalue(), "CUSTOMERS", user.get("email", "system"), user.get("role", "SYSTEM"))
    if getattr(res, "records_created", 0) != 1:
        raise CustomerError("The customer could not be added: " + "; ".join(getattr(res, "errors", None) or [getattr(res, "message", "")])[:200])
    audit_log("CUSTOMER_ADDED_TO_CONTACTS", "master_customers", ref, actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{n} added from its quote requests")
    return {"added": True, "customer_id": ref, "account_id": f"customer:{ref}", "name": n, "message": f"{n} is in Contacts now."}


def request_only(q: Any = "", limit: int = 200) -> list:
    """Customers that exist only on quote requests or jobs (not in the customer list): read-only rows for the Contacts screen, each with its source and an add-to-Contacts action."""
    from app.models.db_models import JobDB, RfqDB
    from app.services import contacts

    have = {_norm(c["name"]) for c in contacts._customers()}
    want = " ".join(str(q or "").split())[:100].casefold()
    rows: Dict[str, Dict[str, Any]] = {}
    with SessionLocal() as db:
        for name, email, at in db.query(RfqDB.customer, RfqDB.contact_email, RfqDB.received_at).filter(RfqDB.retired_at.is_(None)).order_by(RfqDB.id.desc()).limit(3000):
            k = _norm(name)
            if not k or k in have or (want and want not in (name or "").casefold()):
                continue
            r = rows.setdefault(k, {"kind": "customer", "ref": f"request:{name.strip()}", "name": name.strip(), "email": email or "", "phone": "", "contact": "", "source": "quote_request", "in_accounts": False,
                                    "requests": 0, "jobs": 0, "last_order_at": None, "open_orders": 0, "owner": "", "last_request_at": at.isoformat() if at else None})
            r["requests"] += 1
            r["email"] = r["email"] or email or ""
        for (name,) in db.query(JobDB.customer).order_by(JobDB.id.desc()).limit(3000):
            k = _norm(name)
            if not k or k in have or (want and want not in (name or "").casefold()):
                continue
            r = rows.setdefault(k, {"kind": "customer", "ref": f"request:{name.strip()}", "name": name.strip(), "email": "", "phone": "", "contact": "", "source": "job", "in_accounts": False,
                                    "requests": 0, "jobs": 0, "last_order_at": None, "open_orders": 0, "owner": "", "last_request_at": None})
            r["jobs"] += 1
    out = sorted(rows.values(), key=lambda r: r["name"].casefold())[:max(1, min(int(limit), 1000))]
    for r in out:
        r["account_id"] = None
        r["link"] = None
        r["add_to_contacts"] = {"label": f"Add {r['name']} to Contacts", "method": "POST", "path": "/api/v1/customers/promote", "body": {"name": r["name"], "email": r["email"]}, "role": "MANAGER"}
    return out


def add_quote_contact(company: Any, name: Any, email: Any, phone: Any, user: Dict[str, Any], confirm: bool = False, version: Optional[str] = None) -> Dict[str, Any]:
    """Give a customer (an account, or one that so far exists only on requests) a named person to write to about quotes. Operator and up; a preview first when `confirm` is false, and the confirm
    must carry the preview's version. The person goes in the contacts book under the company, so the company page's primary_contact becomes them. Never changes the customer list."""
    from app.models.db_models import VendorContactDB

    from app.services import contact_book, master_vendors
    from app.services import contacts as _contacts

    co = " ".join(str(company or "").split())[:256]
    nm = contact_book.clean_name(name, "the person's name", CustomerError, 256)
    em = str(email or "").strip().lower()
    ph = " ".join(str(phone or "").split())[:60]
    if not co:
        raise CustomerError("Give the company and the person's name.")
    if not contact_book.valid_address(em):
        raise CustomerError("Give one plain email address for the quote contact.")
    if master_vendors.is_internal({"email": em}):
        raise CustomerError("That is Allied's own address, not a customer's quote contact.")
    if _contacts.purpose_of(em) in ("invoices", "shipping"):
        raise CustomerError("That looks like an accounts or billing address. Give the person who handles quotes; the accounts address is kept as the invoice contact.")
    if contact_book.is_vendor_name(co):
        raise CustomerError(f"{co} is a vendor. A quote contact belongs to a customer.")
    if not contact_book.is_customer_name(co):
        raise CustomerError(f"{co} is not a customer, a quote request or a job on file. Pick the customer, or add it to Contacts first.")
    if contact_book.mailbox(em) in contact_book.vendor_addresses():
        raise CustomerError("That address belongs to a vendor, so it cannot be a customer's quote contact.")
    ver = _version(co + "|" + nm, em)
    with SessionLocal() as db:
        want = contact_book.mailbox(em)
        dup = next((c for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(20000) if contact_book.mailbox(c.email) == want), None)
    if dup is not None and _norm(dup.company) != _norm(co):
        raise CustomerError(f"That address is already saved for {dup.company or 'another company'} ({dup.name}).")
    if not confirm:
        return {"added": False, "company": co, "name": nm, "email": em, "version": ver, "already_saved": dup is not None,
                "message": "This is already saved." if dup is not None else "This adds the person as the quote contact. Nothing is sent.",
                "confirm": {"label": f"Add {nm} as the quote contact", "method": "POST", "path": "/api/v1/customers/quote-contact", "body": {"company": co, "name": nm, "email": em, "phone": ph, "confirm": True, "version": ver}}}
    if version != ver:
        raise CustomerError("The details changed since you looked. Look again, then confirm.")
    with SessionLocal() as db:
        if dup is None:
            db.add(VendorContactDB(name=nm, company=co, email=em, phone=ph or None, notes=contact_book.QUOTE_NOTE, created_by=str(user.get("email") or "")[:320]))
            db.commit()
    audit_log("CUSTOMER_QUOTE_CONTACT_ADDED", "customer_contacts", co[:60], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{nm} <{em}>")
    return {"added": True, "company": co, "name": nm, "email": em, "message": f"{nm} is the quote contact for {co}."}
