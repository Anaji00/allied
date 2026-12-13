"""One place that knows which names and addresses belong to customers and which to vendors, so the two never mix: vendor pickers never offer a customer's contact, a vendor is never added with a
customer's name or address, a customer is never made of a vendor, and a vendor mail is never addressed to a customer's contact. Read only; it only looks at lists that already exist."""
import re
import unicodedata
from typing import Any, Optional, Set, Type, Dict

QUOTE_NOTE = "Quote contact"
_ADDRESS = re.compile(r"[A-Za-z0-9._%+'=-]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}")


def norm(name: Any) -> str:
    from app.services.coordination import jobs

    return jobs.norm_name(str(name or ""))


def valid_address(value: Any) -> bool:
    """ONE plain ASCII address: no name in front, no second address, no label starting or ending with a hyphen, no empty label, at most 254 characters (64 before the @)."""
    v = str(value or "").strip()
    return bool(_ADDRESS.fullmatch(v)) and len(v) <= 254 and len(v.split("@", 1)[0]) <= 64 and ".." not in v and not v.startswith(".") and not v.split("@", 1)[0].endswith(".")


def mailbox(value: Any) -> str:
    """The mailbox an address names, for "is this the same address": lower case, spaces trimmed, a +tag in the part before the @ dropped."""
    v = str(value or "").strip().lower()
    local, _, dom = v.partition("@")
    return f"{local.split('+', 1)[0]}@{dom}" if dom else v


def clean_name(name: Any, what: str, exc: Type[Exception], limit: int = 120) -> str:
    """A name for a list: spaces collapsed, invisible and control characters removed, never empty, and never starting with = + - @ (a spreadsheet would run it as a formula)."""
    n = "".join(ch for ch in str(name or "") if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in " \t")
    n = " ".join(n.split())[:limit]
    if not n:
        raise exc(f"Give {what}.")
    if n[0] in "=+-@" or n[0] in "\t\r":
        raise exc(f"{what[0].upper() + what[1:]} cannot start with = + - or @. Start it with a letter or a number.")
    return n


def _customer_keys() -> Set[str]:
    # a request counts as proof of a customer only when it carries a contact address: a name typed on a request with no address proves nothing
    from app.core.database import SessionLocal
    from app.models.db_models import CustomerAliasDB, JobDB, RfqDB
    from app.services import contacts
    from app.services.coordination import blind

    keys = {norm(n) for n in blind.customer_names()} | {norm(c.get("name")) for c in contacts._customers()}
    with SessionLocal() as db:
        for a in db.query(CustomerAliasDB):
            keys.add(norm(a.canonical))
        for (n,) in db.query(RfqDB.customer).filter(RfqDB.retired_at.is_(None), RfqDB.contact_email.isnot(None), RfqDB.contact_email != "").order_by(RfqDB.id.desc()).limit(3000):
            keys.add(norm(n))
        for (n,) in db.query(JobDB.customer).order_by(JobDB.id.desc()).limit(3000):
            keys.add(norm(n))
    return {k for k in keys if k}


def _vendor_keys() -> Set[str]:
    from app.services import master_vendors
    from app.services.coordination import blind

    return {k for k in ({norm(n) for n in blind.vendor_names()} | {norm(r.get("vendor_name")) for r in master_vendors.rows().values()}) if k}


def is_vendor_name(name: Any) -> bool:
    k = norm(name)
    return bool(k) and k in _vendor_keys()


def is_customer_name(name: Any) -> bool:
    k = norm(name)
    return bool(k) and k in _customer_keys() and k not in _vendor_keys()


def vendor_addresses() -> Set[str]:
    """Mailboxes that belong to vendors: the master list, the vendor cache, and people saved under a vendor's company."""
    from app.core.database import SessionLocal
    from app.models.db_models import VendorContactDB
    from app.services import master_vendors
    from app.services.coordination import blind

    out = {mailbox(r.get("email")) for r in master_vendors.rows().values() if r.get("email")}
    out |= {mailbox(v.get("email")) for v in blind._matcher().vendors_cache.values() if v.get("email")}
    vkeys = _vendor_keys()
    with SessionLocal() as db:
        for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(20000):
            if norm(c.company) in vkeys:
                out.add(mailbox(c.email))
    return {a for a in out if "@" in a}


def customer_addresses() -> Set[str]:
    """Mailboxes that belong to customers: the customer list's own addresses, and people saved under a customer's company (a quote contact is always one)."""
    from app.core.database import SessionLocal
    from app.models.db_models import VendorContactDB
    from app.services import contacts
    from app.services.coordination import blind

    out: Set[str] = set()
    for c in list(blind._matcher().customers_cache.values()) + list(contacts._customers()):
        for key in ("email", "quote_email", "shipping_email", "accounts_email"):
            if c.get(key):
                out.add(mailbox(c.get(key)))
    ckeys, vkeys = _customer_keys(), _vendor_keys()
    with SessionLocal() as db:
        for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(20000):
            k = norm(c.company)
            if k not in vkeys and (str(c.notes or "").startswith(QUOTE_NOTE) or k in ckeys):
                out.add(mailbox(c.email))
    return {a for a in out if "@" in a}


def is_customer_contact_row(company: Any, notes: Any, ckeys: Optional[Set[str]] = None, vkeys: Optional[Set[str]] = None) -> bool:
    k = norm(company)
    vkeys = _vendor_keys() if vkeys is None else vkeys
    if k and k in vkeys:
        return False
    if str(notes or "").startswith(QUOTE_NOTE):
        return True
    ckeys = _customer_keys() if ckeys is None else ckeys
    return bool(k) and k in ckeys


def _our_domains() -> Set[str]:
    from app.config import settings

    raw = str(getattr(settings, "MAIL_OUR_DOMAINS", "") or "") + "," + str(getattr(settings, "EMAIL_FROM", "") or "").rpartition("@")[2] + ",alliedweldingsystems.com"
    return {d.strip().casefold().lstrip("@") for d in raw.split(",") if d.strip()}


def _domain_clash(dom: str, domains: Set[str]) -> bool:
    return any(dom == d or dom.endswith("." + d) or d.endswith("." + dom) for d in domains if d)


_LIVE_STATUSES = ("NEW", "ACKNOWLEDGED", "CLARIFYING", "WAITING_VENDOR", "PRICING", "QUOTE_SENT", "WON")


def saved_customer_address(customer: Any, exclude_rfq_id: Any = None) -> Dict[str, Any]:
    """See `_saved_customer_address`; asked once per customer inside one screen build."""
    from app.core import memo

    return memo.kept(f"contact_book.saved_address:{norm(customer)}:{exclude_rfq_id}", lambda: _saved_customer_address(customer, exclude_rfq_id))


def _saved_customer_address(customer: Any, exclude_rfq_id: Any = None) -> Dict[str, Any]:
    """The address already saved for this customer, so nobody types it twice. ONLY a CONFIRMED source is used: the customer list's primary contact, a quote contact someone saved, or the address on
    another request of that company that Allied has already answered (acknowledged or quoted) and that is not lost or no-bid. An address that only arrived on an unanswered inbound request is never used
    (a stranger could copy a company name): it comes back as {"suggestion": {email, email_source}} for a person to confirm. Every address is checked like a PO recipient: one plain address, not a vendor's
    (mailbox, or any mailbox at a vendor's domain, parent or sub domain), not Allied's (any subdomain), not an accounts or billing address, and free mail only when it is the customer list's own or a saved
    quote contact. Returns {email, email_source}, {suggestion:{...}} or {}."""
    from app.core.database import SessionLocal
    from app.models.db_models import RfqDB, VendorContactDB
    from app.services import contacts, quote_ai

    key = norm(customer)
    if not key or is_vendor_name(customer):
        return {}
    vend = vendor_addresses()
    vdoms = {m.rsplit("@", 1)[-1] for m in vend if "@" in m} - quote_ai._FREE_MAIL
    ours = _our_domains()

    def ok(addr: Any, own_contact: bool = False) -> bool:
        a = str(addr or "").strip()
        if not a or not valid_address(a) or any(label.startswith("xn--") for label in a.casefold().rpartition("@")[2].split(".")):
            return False
        mb = mailbox(a)
        local, _, dom = mb.partition("@")
        if mb in vend or contacts.purpose_of(a) == "invoices" or re.match(r"^(accounts?|ap|ar|billing|invoices?|payables?|finance|accounting)([._+-]|$)", local):
            return False
        if _domain_clash(dom, ours) or (dom not in quote_ai._FREE_MAIL and _domain_clash(dom, vdoms)):
            return False
        if dom in quote_ai._FREE_MAIL and not own_contact:
            return False
        return True

    try:
        for c in contacts._customers():
            if norm(c.get("name") or c.get("customer_name")) == key:
                for f in ("quote_email", "email"):
                    if ok(c.get(f), own_contact=True):
                        return {"email": str(c[f]).strip(), "email_source": f"customer_primary_contact ({f})"}
    except Exception:  # noqa: BLE001 - the customer list is a convenience here
        pass
    suggestion: Dict[str, Any] = {}
    with SessionLocal() as db:
        for c in db.query(VendorContactDB).filter(VendorContactDB.email.isnot(None)).limit(20000):
            if norm(c.company) == key and str(c.notes or "").startswith(QUOTE_NOTE) and ok(c.email, own_contact=True):
                return {"email": str(c.email).strip(), "email_source": "saved_quote_contact"}
        rows = db.query(RfqDB.id, RfqDB.number, RfqDB.customer, RfqDB.contact_email, RfqDB.status, RfqDB.acknowledged_at, RfqDB.quoted_at).filter(RfqDB.contact_email.isnot(None)).order_by(RfqDB.id.desc()).limit(5000).all()
        for rid, number, cust, addr, status, acked, quoted in rows:
            if rid == exclude_rfq_id or norm(cust) != key or status in ("LOST", "NO_BID") or not ok(addr):
                continue
            if acked is not None or quoted is not None or status in ("QUOTE_SENT", "WON"):
                return {"email": str(addr).strip(), "email_source": f"another_request_of_this_customer ({number}, answered)"}
            if status not in _LIVE_STATUSES:
                continue                                                               # an address is only ever suggested from a request in a known live status
            suggestion = suggestion or {"email": str(addr).strip(), "email_source": f"unconfirmed_request_of_this_customer ({number})"}
    return {"suggestion": suggestion} if suggestion else {}
