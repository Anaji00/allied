"""Company pages: one place per customer, vendor or carrier with its people, open jobs and quotes, plants and a merged timeline. READ ONLY: nothing here writes, sends or changes anything.

It reuses what the app already has and invents no second matcher:
  - the lists and counts come from `contacts.listing` (the master customer and vendor lists, carriers from shipments and the rate card);
  - a company's name is matched to jobs, quotes, orders and mail the same way everywhere: `organize.resolve` (listed spellings and families) first, then the normalised name (`jobs.norm_name`);
  - the people are the master list's contact, the vendor-contacts list rows for that company, and the addresses on its quotes;
  - plants come from the equipment register (the same one the reorder reminders read).
Prices, margins and vendor cost are for managers and administrators only; everyone else gets null in those fields."""
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from app.core.database import SessionLocal
from app.models.db_models import (AiSuggestionDB, ItemUpdateDB, JobDB, MailLogDB, OrderDB, OutboundMailDB, PurchaseOrderDB, RfqDB, ShipmentDB, VendorContactDB, VendorJobDB)

KINDS = ("customer", "vendor", "carrier")
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com", "hotmail.com", "icloud.com", "me.com", "mac.com", "aol.com", "qq.com", "foxmail.com", "163.com", "126.com", "139.com",
             "sina.com", "sohu.com", "yeah.net", "live.com", "msn.com", "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net", "gmx.de", "mail.com", "zoho.com", "yandex.com", "yandex.ru", "fastmail.com",
             "comcast.net", "att.net", "sbcglobal.net", "bellsouth.net", "verizon.net", "cox.net", "charter.net", "earthlink.net", "optonline.net", "rogers.com", "shaw.ca", "sympatico.ca", "bell.net",
             "btinternet.com", "virginmedia.com", "orange.fr", "web.de", "t-online.de", "naver.com", "daum.net", "rediffmail.com",
             "aliyun.com", "vip.163.com", "vip.qq.com", "vip.126.com", "sina.cn", "tom.com", "21cn.com", "189.cn", "mail.ru", "rambler.ru", "bk.ru", "list.ru", "inbox.ru",
             "juno.com", "netzero.net", "netzero.com", "windstream.net", "frontier.com", "centurylink.net", "embarqmail.com", "rr.com", "twc.com", "cableone.net", "pacbell.net", "swbell.net",
             "ameritech.net", "prodigy.net", "flash.net", "ntlworld.com", "sky.com", "talktalk.net", "blueyonder.co.uk", "inbox.com", "email.com", "rocketmail.com", "hushmail.com", "tutanota.com",
             "tutanota.de", "tuta.io", "tuta.com", "hey.com", "duck.com", "libero.it", "terra.com", "terra.com.br", "uol.com.br", "bol.com.br", "telefonica.net", "fpt.vn", "vnn.vn", "vnpt.vn",
             "zoho.eu", "yandex.com.tr", "mailfence.com", "posteo.de", "posteo.net", "runbox.com", "gmx.at", "gmx.ch", "gmx.fr", "gmx.co.uk", "mac.com", "sbcglobal.net", "me.com", "live.ca"}
FREE_MAIL_FAMILIES = re.compile(r"^(?:yahoo|hotmail|outlook|live|gmail|msn|aol|icloud|gmx|proton|protonmail)\.[a-z.]+$")        # yahoo.co.uk, hotmail.ca, outlook.com.au ...
ORDER_DONE = {"SHIPPED", "CLOSED", "CANCELLED", "DELIVERED", "INVOICED", "COMPLETE", "COMPLETED"}
QUOTE_DONE = {"WON", "LOST", "CLOSED", "CANCELLED"}
PO_OPEN = {"DRAFT", "APPROVED", "SENDING", "SENT", "ACKNOWLEDGED"}


class AccountError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _manager(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


def _money(v: Any, user: Dict[str, Any]) -> Optional[str]:
    if v is None or not _manager(user):
        return None
    return f"{float(v):.2f}"


def _iso(at: Any) -> Optional[str]:
    if at is None:
        return None
    if isinstance(at, datetime):
        return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).isoformat()
    return str(at)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").casefold()).strip("-")[:80]


def account_id(kind: str, ref: str, name: str = "") -> str:
    return f"{kind}:{_slug(ref) if kind == 'carrier' else ref}"


def _canon_key(name: Any) -> str:
    """The key two spellings of one company share: its listed company (alias or family) when there is one, else the normalised name."""
    from app.services import organize
    from app.services.coordination import jobs

    n = str(name or "").strip()
    if not n:
        return ""
    try:
        company = organize.resolve(n).get("company")
    except Exception:  # noqa: BLE001 - a lookup that fails only means "no listed spelling"
        company = None
    return jobs.norm_name(company or n)


def _find(kind: str, ref: str) -> Dict[str, Any]:
    from app.services import contacts

    if kind not in KINDS:
        raise AccountError(404, "There is no such kind of company. Use customer, vendor or carrier.")
    for r in contacts.listing(kind, limit=1000)["items"]:
        if account_id(kind, r["ref"]) == f"{kind}:{ref}" or str(r["ref"]) == ref or _slug(r["ref"]) == ref:
            return r
    raise AccountError(404, "There is no such company.")


def _split(account: str) -> List[str]:
    kind, _, ref = str(account or "").partition(":")
    if not kind or not ref:
        raise AccountError(404, "A company id looks like customer:123, vendor:45 or carrier:some-forwarder.")
    return [kind, ref]


def vendor_account_ids() -> Dict[str, str]:
    """Normalised vendor name -> the id of its company page, from the master vendor list (the same list /accounts reads). Use `account_for(name, ids)` to look a name up; a vendor that is not on the master list has no page."""
    from app.services import contacts

    out: Dict[str, str] = {}
    for r in contacts.listing("vendor", limit=1000)["items"]:
        out.setdefault(_canon_key(r["name"]), account_id("vendor", r["ref"]))
    return out


def account_for(name: Any, ids: Dict[str, str]) -> Optional[str]:
    k = _canon_key(name)
    return ids.get(k) if k else None


# ---------------------------------------------------------------------------------------------------- list

def listing(user: Dict[str, Any], kind: str = "", q: str = "", limit: int = 200) -> Dict[str, Any]:
    from app.services import contacts

    kinds = [kind] if kind else list(KINDS)
    if kind and kind not in KINDS:
        raise AccountError(422, "The kind must be customer, vendor or carrier.")
    jobs_by, quotes_by = _counts()
    items: List[Dict[str, Any]] = []
    for k in kinds:
        for r in contacts.listing(k, q=q, limit=1000)["items"]:
            key = _canon_key(r["name"])
            items.append({"id": account_id(k, r["ref"]), "kind": k, "name": r["name"], "email": r.get("email") or None, "phone": r.get("phone") or None, "contact": r.get("contact") or None,
                          "open_orders": r.get("open_orders", 0), "open_jobs": jobs_by.get(key, 0) if k == "customer" else 0, "open_quotes": quotes_by.get(key, 0) if k == "customer" else 0,
                          "last_order_at": r.get("last_order_at"), "link": f"/accounts/{account_id(k, r['ref'])}"})
    items.sort(key=lambda r: r["name"].casefold())
    limit = max(1, min(int(limit), 1000))
    return {"total": len(items), "count": len(items[:limit]), "items": items[:limit]}


def _counts():
    jobs_by: Dict[str, int] = {}
    quotes_by: Dict[str, int] = {}
    with SessionLocal() as db:
        for (cust,) in db.query(JobDB.customer).filter(JobDB.closed_at.is_(None), JobDB.retired_at.is_(None)):
            k = _canon_key(cust)
            if k:
                jobs_by[k] = jobs_by.get(k, 0) + 1
        for cust, st, closed in db.query(RfqDB.customer, RfqDB.status, RfqDB.closed_at).filter(RfqDB.retired_at.is_(None)):
            if closed is None and str(st or "").upper() not in QUOTE_DONE:
                k = _canon_key(cust)
                if k:
                    quotes_by[k] = quotes_by.get(k, 0) + 1
    return jobs_by, quotes_by


# --------------------------------------------------------------------------------------------------- detail

def _people(db, row: Dict[str, Any], key: str, quote_rows: List[RfqDB], saved: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    from app.services.contacts import purpose_of

    people: Dict[str, Dict[str, Any]] = {}

    def add(name: Any, email: Any, phone: Any, source: str, note: Any = None) -> None:
        e = str(email or "").strip().lower()
        k = e or str(name or "").strip().casefold()
        if not k:
            return
        p = people.setdefault(k, {"name": None, "email": None, "phone": None, "purpose": None, "sources": []})
        p["name"] = p["name"] or (str(name).strip() if name else None)
        p["email"] = p["email"] or (e or None)
        p["phone"] = p["phone"] or (str(phone).strip() if phone else None)
        p["purpose"] = p["purpose"] or (purpose_of(e) or None)
        if note and "quote" in str(note).casefold():
            p["role"] = "quote contact"                                    # saved on purpose as the person to write to about quotes
        if source not in p["sources"]:
            p["sources"].append(source)

    add(row.get("contact"), row.get("email"), row.get("phone"), "master list")
    if row.get("quote_email"):
        add(None, row["quote_email"], None, "quote contact")
    if row.get("shipping_email"):
        add(None, row["shipping_email"], None, "shipping contact")
    for c in (saved if saved is not None else db.query(VendorContactDB).filter(VendorContactDB.company.isnot(None)).limit(5000)):
        if _canon_key(c.company) == key:
            add(c.name, c.email, c.phone, "vendor contacts", c.notes)
    for r in quote_rows:
        if r.contact_email:
            add(None, r.contact_email, None, "quote request")
    return sorted(people.values(), key=lambda p: ((p["name"] or p["email"] or "").casefold()))


def annotate_roles(rows: List[Dict[str, Any]]) -> None:
    """Give each customer row of the Contacts list the SAME primary_contact, accounts_email, shipping_email and "no quote contact" note the company page shows: one function (contact_roles) over the
    same people, read fresh from the saved contacts and the quote requests (no cache), so saving a quote contact shows in both at once."""
    from app.services.contacts import purpose_of

    if not rows:
        return
    with SessionLocal() as db:
        saved = list(db.query(VendorContactDB).filter(VendorContactDB.company.isnot(None)).limit(5000))
        rfqs_by: Dict[str, List[RfqDB]] = {}
        for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None)).all():
            rfqs_by.setdefault(_canon_key(r.customer), []).append(r)
        for row in rows:
            key = _canon_key(row.get("name"))
            people = _people(db, row, key, rfqs_by.get(key, []), saved)
            roles = contact_roles(row, people)
            row.update(primary_contact=roles["primary_contact"], accounts_email=roles["accounts_email"], shipping_email=roles["shipping_email"], people_count=len(people))
            row["accounts_contact"] = row.get("contact") or ""                                              # the person the master list names (usually accounts), kept apart
            pc = roles["primary_contact"]
            row["contact"] = (pc.get("name") or pc.get("email") or "") if pc else ""                      # the Contact column: the quote/sales person first
            only_accounts = bool(roles["accounts_email"]) and roles["primary_contact"] is None
            row["quote_contact_note"] = "No quote contact on file: only an accounts address is known." if only_accounts else None


def contact_roles(row: Dict[str, Any], people: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{primary_contact, accounts_email, shipping_email} for a company header. The person to write to about quotes and sales comes first: an explicit quote contact, then an address that
    is for quotes, then a named person or a quote-request sender; an accounts/billing address is NEVER the primary contact, it is only the invoice contact (accounts_email)."""
    def pick(p, why):
        return {"name": p.get("name"), "email": p.get("email"), "phone": p.get("phone"), "why": why} if p else None

    live = [p for p in people if p.get("email") or p.get("name")]
    not_acct = [p for p in live if p.get("purpose") != "invoices" and p.get("purpose") != "shipping"]
    quote_email = str(row.get("quote_email") or "").strip().lower()
    chosen = (pick(next((p for p in not_acct if p.get("role") == "quote contact"), None), "saved as the quote contact")
              or pick(next((p for p in not_acct if quote_email and p.get("email") == quote_email), None), "the quote contact on file")
              or pick(next((p for p in not_acct if p.get("purpose") == "quotes"), None), "an address for quotes and sales")
              or pick(next((p for p in not_acct if p.get("name") and "quote request" in p.get("sources", [])), None), "sent us a quote request")
              or pick(next((p for p in not_acct if p.get("name")), None), "a named contact")
              or pick(next((p for p in not_acct if "quote request" in p.get("sources", [])), None), "sent us a quote request")
              or pick(next(iter(not_acct), None), "the only contact on file"))
    acct = next((p["email"] for p in live if p.get("purpose") == "invoices" and p.get("email")), None)
    ship = str(row.get("shipping_email") or "").strip().lower() or next((p["email"] for p in live if p.get("purpose") == "shipping" and p.get("email")), None)
    return {"primary_contact": chosen, "accounts_email": acct, "shipping_email": ship or None,
            "primary_contact_note": None if chosen else ("Only an accounts address is on file: add someone to write to about quotes." if acct else "No contact is on file.")}


def _plants(customer_ref: str, customer_name: str) -> List[Dict[str, Any]]:
    """The customer's plants from the equipment register, with what is due soon at each (the same figures the reorder reminders use). Empty when there is no register."""
    try:
        from app.services.sales_service import SalesService

        equip = SalesService().get_predictive_equipment(customer_ref)
    except Exception:  # noqa: BLE001 - no register or a bad one: no plants listed
        return []
    out: Dict[str, Dict[str, Any]] = {}
    for e in equip:
        p = out.setdefault(e.plant_location or "(no plant named)", {"plant": e.plant_location or "(no plant named)", "equipment": 0, "due_soon": 0, "soonest_days": None})
        p["equipment"] += 1
        d = int(e.days_remaining)
        if d <= 45:
            p["due_soon"] += 1
        p["soonest_days"] = d if p["soonest_days"] is None else min(p["soonest_days"], d)
    return sorted(out.values(), key=lambda p: (p["soonest_days"] is None, p["soonest_days"] if p["soonest_days"] is not None else 0, p["plant"].casefold()))


def detail(account: str, user: Dict[str, Any]) -> Dict[str, Any]:
    kind, ref = _split(account)
    row = _find(kind, ref)
    key = _canon_key(row["name"])
    out: Dict[str, Any] = {"id": account_id(kind, row["ref"]), "kind": kind, "name": row["name"], "email": row.get("email") or None, "phone": row.get("phone") or None,
                           "last_order_at": row.get("last_order_at"), "open_orders": row.get("open_orders", 0), "people": [], "open_jobs": [], "open_quotes": [], "open_orders_list": [],
                           "open_purchase_orders": [], "open_shipments": [], "plants": [], "can_see_money": _manager(user)}
    if kind == "customer":
        from app.services import customer_invoicing

        out.update(customer_invoicing.of_row(row))
    with SessionLocal() as db:
        if kind == "customer":
            quote_rows = [r for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None)).all() if _canon_key(r.customer) == key]
            out["people"] = _people(db, row, key, quote_rows)
            out.update(contact_roles(row, out["people"]))
            for j in db.query(JobDB).filter(JobDB.closed_at.is_(None), JobDB.retired_at.is_(None)).order_by(JobDB.id.desc()).all():
                if _canon_key(j.customer) == key:
                    o = db.query(OrderDB).filter(OrderDB.sales_order_number == j.sales_order_number).first() if j.sales_order_number else None
                    out["open_jobs"].append({"ref": j.ref, "title": j.title, "sales_order_number": j.sales_order_number, "created_at": _iso(j.created_at), "amount": _money(o.total_revenue, user) if o else None,
                                             "link": f"/jobs/{j.ref}"})
            for r in quote_rows:
                if r.closed_at is None and str(r.status or "").upper() not in QUOTE_DONE:
                    out["open_quotes"].append({"number": r.number, "subject": r.subject, "status": r.status, "received_at": _iso(r.received_at), "quoted_at": _iso(r.quoted_at), "quote_number": r.quote_number,
                                               "amount": _money(r.quote_amount, user), "owner": r.owner_email, "link": f"/rfqs/{r.number}"})
            for o in db.query(OrderDB).order_by(OrderDB.id.desc()).limit(3000):
                if (str(o.customer_id or "") == str(row["ref"]) or _canon_key(o.customer_name) == key) and str(o.status or "").upper() not in ORDER_DONE:
                    out["open_orders_list"].append({"sales_order_number": o.sales_order_number, "customer_po_number": o.customer_po_number, "status": o.status, "created_at": _iso(o.created_at),
                                                    "amount": _money(o.total_revenue, user), "margin_pct": (f"{float(o.gross_margin_pct):.1f}" if (o.gross_margin_pct is not None and _manager(user)) else None),
                                                    "link": f"/orders/{o.sales_order_number}"})
            out["plants"] = _plants(str(row["ref"]), row["name"])
        elif kind == "vendor":
            out["people"] = _people(db, row, key, [])
            for p in db.query(PurchaseOrderDB).order_by(PurchaseOrderDB.id.desc()).limit(3000):
                if _canon_key(p.vendor) == key and p.status in PO_OPEN:
                    job = db.get(JobDB, p.job_id)
                    total = sum(float(ln.get("amount") if ln.get("amount") not in (None, "") else float(ln.get("quantity", ln.get("qty", 0)) or 0) * float(ln.get("unit_cost") or 0))
                                for ln in (p.lines or []) if isinstance(ln, dict))
                    out["open_purchase_orders"].append({"po_number": p.po_number, "status": p.status, "job_ref": job.ref if job else None, "sent_at": _iso(p.sent_at), "total": _money(total, user),
                                                        "link": f"/jobs/{job.ref}" if job else None})
            for v in db.query(VendorJobDB).order_by(VendorJobDB.id.desc()).limit(3000):
                if _canon_key(v.vendor) == key and not v.shipped_on:
                    out["open_jobs"].append({"ref": str(v.id), "title": v.description, "po_number": v.po_number, "status": v.status, "promised_on": v.promised_on, "eta_on": v.eta_on, "link": "/vendors"})
            for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None), RfqDB.closed_at.is_(None)).all():
                if r.vendor and _canon_key(r.vendor) == key:
                    out["open_quotes"].append({"number": r.number, "subject": r.subject, "status": r.status, "received_at": _iso(r.received_at), "quoted_at": None, "quote_number": None, "amount": None, "owner": r.owner_email,
                                               "link": f"/rfqs/{r.number}"})
        else:
            out["people"] = _people(db, row, key, [])
        for s in db.query(ShipmentDB).order_by(ShipmentDB.id.desc()).limit(3000):
            if s.status in ("DELIVERED", "EMPTY_RETURNED", "CANCELLED"):
                continue
            if kind == "carrier" and key in {_canon_key(s.forwarder), _canon_key(s.carrier)}:
                out["open_shipments"].append(_ship(s))
    if kind == "customer":
        out["open_shipments"] = _customer_shipments(key)
    return out


def _ship(s: ShipmentDB) -> Dict[str, Any]:
    return {"id": s.id, "reference": s.reference, "container_no": s.container_no, "status": s.status, "forwarder": s.forwarder, "eta": s.eta_current or s.eta_original, "link": "/shipments"}


def _customer_shipments(key: str) -> List[Dict[str, Any]]:
    """Open shipments of the customer's jobs: a shipment is named for its vendor PO ("PO 1234"), and that PO belongs to a job."""
    out: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        refs = set()
        for j in db.query(JobDB).filter(JobDB.retired_at.is_(None)).all():
            if _canon_key(j.customer) == key:
                for p in db.query(PurchaseOrderDB).filter(PurchaseOrderDB.job_id == j.id, PurchaseOrderDB.po_number.isnot(None)):
                    refs.add(f"PO {p.po_number}")
        if refs:
            for s in db.query(ShipmentDB).filter(ShipmentDB.reference.in_(refs)):
                if s.status not in ("DELIVERED", "EMPTY_RETURNED", "CANCELLED"):
                    out.append(_ship(s))
    return out


# ------------------------------------------------------------------------------------------------- timeline

def _own_domains() -> set:
    """Allied's own mail domains: an address there is staff, never the company's own."""
    from app.config import settings

    raw = str(settings.MAIL_OUR_DOMAINS or "") + "," + str(settings.EMAIL_FROM or "").rpartition("@")[2] + ",alliedweldingsystems.com"
    return {d.strip().lower() for d in raw.replace(";", ",").split(",") if d.strip()}


def _is_public(domain: str) -> bool:
    d = domain.lower().strip(".")
    if d in FREE_MAIL or FREE_MAIL_FAMILIES.match(d):
        return True
    return any(d.endswith("." + p) for p in FREE_MAIL) or bool(re.match(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:yahoo|hotmail|outlook|live|gmail|msn|aol|icloud|gmx|proton|protonmail)\.[a-z.]+$", d))      # a subdomain of a public provider (m.163.com, mx.mail.ru) is public too


def _addresses(people: List[Dict[str, Any]]) -> List[str]:
    """The company's own known addresses: not Allied's staff addresses."""
    own = _own_domains()
    return sorted({p["email"] for p in people if p.get("email") and "@" in p["email"] and p["email"].rsplit("@", 1)[1].lower() not in own})


def _domains(emails: List[str]) -> List[str]:
    """The company's own mail domains: never Allied's own, and never a public provider (gmail, yahoo.co.uk, comcast.net ...)."""
    own = _own_domains()
    return sorted({e.split("@", 1)[1].lower() for e in emails if "@" in e and e.split("@", 1)[1].lower() not in own and not _is_public(e.split("@", 1)[1])})


_ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def _mail_is_theirs(text: str, emails: List[str], domains: List[str]) -> bool:
    """True when an address in the sender/recipient text IS one of the company's addresses, or sits in exactly one of its domains. Whole addresses and whole domains only: "bob@oc.com" is not "rbob@oc.com",
    and "oc.com" is not "oc.com.au"."""
    want_addr, want_dom = set(emails), set(domains)
    for m in _ADDR.finditer(text.casefold()):
        addr = m.group(0).strip(".")
        if addr in want_addr or m.group(1).strip(".") in want_dom:
            return True
    return False


def _first_name(email: Any) -> str:
    local = str(email or "someone").split("@")[0]
    return local.replace(".", " ").title() or "Someone"


NOTE_KINDS = ("call", "note", "meeting")
NOTE_FEATURE = "account_note"
MAX_NOTE = 4000


def _note_text(text: str, user: Dict[str, Any]) -> str:
    """The note as this person may read it: a manager sees it whole; anyone else gets amounts and prices taken out."""
    if _manager(user):
        return text
    from app.services import my_day

    return str(my_day._no_money(text))


def add_note(account: str, kind: str, text: Any, when: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    """A typed call, note or meeting on a company's page (staff only). Stored with the company's id, audited, shown in its timeline; nothing is sent to anyone."""
    from app.core.audit import audit_log

    kind = str(kind or "").strip().lower()
    if kind not in NOTE_KINDS:
        raise AccountError(422, "Say what this is: " + ", ".join(NOTE_KINDS) + ".")
    if not isinstance(text, str) or not text.strip():
        raise AccountError(422, "Write what happened.")
    body = text.strip()
    if len(body) > MAX_NOTE:
        raise AccountError(422, f"Keep it under {MAX_NOTE:,} characters.")
    at = datetime.now(timezone.utc)
    if when not in (None, ""):
        try:
            at = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
        except ValueError:
            raise AccountError(422, "Give the time as a date or date and time, like 2026-12-05 or 2026-12-05T14:30.") from None
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if at > datetime.now(timezone.utc) + timedelta(days=1):
            raise AccountError(422, "A call or meeting that already happened cannot be in the future.")
    d = detail(account, user)                                    # unknown company: AccountError 404
    with SessionLocal() as db:
        row = AiSuggestionDB(feature=NOTE_FEATURE, status="INFO", title=kind, reference=d["id"], provider="manual", needs_review=False,
                             input={"kind": kind, "text": body, "when": at.isoformat()}, created_at=at, created_by=user.get("email", ""))
        db.add(row)
        db.commit()
        nid = row.id
    audit_log(action="ACCOUNT_NOTE_ADDED", resource_type="ACCOUNT", resource_id=d["id"][:60], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{kind}, {len(body)} characters")
    return {"id": nid, "account_id": d["id"], "name": d["name"], "kind": kind, "text": _note_text(body, user), "when": at.isoformat(), "by": user.get("email", ""), "message": "Saved to the company timeline. Nothing was sent."}


def timeline(account: str, user: Dict[str, Any], limit: int = 50, kinds: str = "", include_maybe: bool = False) -> Dict[str, Any]:
    kind, ref = _split(account)
    d = detail(account, user)
    key = _canon_key(d["name"])
    want = {k.strip() for k in str(kinds or "").split(",") if k.strip()}
    emails = _addresses(d["people"])
    domains: List[str] = []                       # mail is matched by the company's own known addresses only: another person at the same domain is not assumed to be this company's mail
    events: List[Dict[str, Any]] = []

    def add(at: Any, ev_kind: str, title: str, sub: str = "", link: Optional[str] = None, amount: Optional[str] = None, ref_: Optional[str] = None, upcoming: bool = False) -> None:
        if want and ev_kind not in want:
            return
        events.append({"at": _iso(at), "kind": ev_kind, "title": title, "sub": sub, "ref": ref_, "link": link, "amount": amount, "upcoming": upcoming})

    with SessionLocal() as db:
        if kind == "customer":
            my_jobs = [j for j in db.query(JobDB).filter(JobDB.retired_at.is_(None)).all() if _canon_key(j.customer) == key]
            for j in my_jobs:
                add(j.created_at, "job", f"Job {j.ref} started", j.title or "", f"/jobs/{j.ref}", ref_=j.ref)
                if j.closed_at:
                    add(j.closed_at, "job", f"Job {j.ref} closed", j.title or "", f"/jobs/{j.ref}", ref_=j.ref)
            my_rfqs = [r for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None)).all() if _canon_key(r.customer) == key]
            for r in my_rfqs:
                add(r.received_at, "quote", f"Quote request {r.number} received", r.subject or "", f"/rfqs/{r.number}", ref_=r.number)
                if r.quoted_at:
                    add(r.quoted_at, "quote", f"Quote {r.quote_number or r.number} sent", r.subject or "", f"/rfqs/{r.number}", _money(r.quote_amount, user), r.number)
                if r.closed_at:
                    add(r.closed_at, "quote", f"Quote {r.number} closed", (r.close_reason or r.status or ""), f"/rfqs/{r.number}", ref_=r.number)
            orders = [o for o in db.query(OrderDB).order_by(OrderDB.id.desc()).limit(3000) if str(o.customer_id or "") == str(ref) or _canon_key(o.customer_name) == key]
            for o in orders:
                add(o.created_at, "order", f"Order {o.sales_order_number or ''} for PO {o.customer_po_number or ''}".strip(), str(o.status or ""), f"/orders/{o.sales_order_number}", _money(o.total_revenue, user), o.sales_order_number)
            note_refs = [("rfq", r.number) for r in my_rfqs] + [("order", o.sales_order_number) for o in orders if o.sales_order_number]
            for s in _customer_shipments(key):
                row = db.get(ShipmentDB, s["id"])
                add(row.last_update_at or row.created_at, "shipment", f"Shipment {s['reference'] or s['id']}", str(s["status"] or ""), "/shipments", ref_=str(s["id"]))
            for p in d["plants"]:
                if p["due_soon"]:
                    from urllib.parse import quote as _q
                    add(None, "reorder", f"{p['due_soon']} part(s) due for replacement at {p['plant']}", f"soonest in {p['soonest_days']} days", f"/jobs?q={_q(p['plant'])}", upcoming=True)
        elif kind == "vendor":
            for p in db.query(PurchaseOrderDB).order_by(PurchaseOrderDB.id.desc()).limit(3000):
                if _canon_key(p.vendor) == key:
                    job = db.get(JobDB, p.job_id)
                    add(p.sent_at or p.approved_at, "order", f"Purchase order {p.po_number or '(draft)'}", p.status or "", f"/jobs/{job.ref}" if job else None, ref_=p.po_number)
            for v in db.query(VendorJobDB).order_by(VendorJobDB.id.desc()).limit(3000):
                if _canon_key(v.vendor) == key and v.promised_on:
                    add(v.promised_on, "job", f"Promised ship date for {v.po_number or v.description}", v.status or "", "/vendors", ref_=str(v.id), upcoming=v.promised_on > _iso(datetime.now(timezone.utc))[:10])
            note_refs = [("vendor_job", str(v.id)) for v in db.query(VendorJobDB).limit(3000) if _canon_key(v.vendor) == key]
        else:
            note_refs = []
            for s in db.query(ShipmentDB).order_by(ShipmentDB.id.desc()).limit(3000):
                if key in {_canon_key(s.forwarder), _canon_key(s.carrier)}:
                    add(s.last_update_at or s.created_at, "shipment", f"Shipment {s.reference or s.id}", str(s.status or ""), "/shipments", ref_=str(s.id))
                    note_refs.append(("shipment", str(s.id)))
        # notes (comments on this company's records)
        for it, rf in note_refs[:500]:
            for n in db.query(ItemUpdateDB).filter(ItemUpdateDB.item_type == it, ItemUpdateDB.item_ref == rf, ItemUpdateDB.deleted_at.is_(None)).limit(50):
                add(n.created_at, "note", f"{n.author_name or n.author_email} wrote a note", (n.body or "")[:200], None, ref_=rf)
        # emails: any mail to or from this company's known addresses or its own domain
        if emails or domains:
            for m in db.query(MailLogDB).order_by(MailLogDB.id.desc()).limit(5000):
                if _mail_is_theirs(f"{m.sender or ''} {m.recipients or ''}", emails, domains):
                    add(m.received_at or m.created_at, "email", m.subject or "(no subject)", f"{'sent by us' if m.direction == 'out' else 'received'} · {m.summary or ''}"[:200], None, ref_=m.message_id)
            for m in db.query(OutboundMailDB).filter(OutboundMailDB.status == "SENT").order_by(OutboundMailDB.id.desc()).limit(3000):
                if _mail_is_theirs(f"{m.to_addr or ''} {m.intended_to or ''}", emails, domains):
                    add(m.created_at, "email", m.subject or "(no subject)", "sent by us", None, ref_=m.message_id)
        # mail the matcher or a person linked to this company page (maybe-mail only when asked for)
        from app.services import mail_accounts

        have = {e["ref"] for e in events if e["kind"] == "email"}
        for m in db.query(MailLogDB).filter(MailLogDB.account_id == d["id"]).order_by(MailLogDB.id.desc()).limit(3000):
            if m.message_id not in have:
                have.add(m.message_id)
                add(m.received_at or m.created_at, "email", m.subject or "(no subject)", f"{'sent by us' if m.direction == 'out' else 'received'} · {m.account_match or 'matched'} · {m.summary or ''}"[:200], None, ref_=m.message_id)
        if include_maybe:
            maps = mail_accounts._maps()
            for m in db.query(MailLogDB).filter(MailLogDB.account_match == "maybe").order_by(MailLogDB.id.desc()).limit(3000):
                if m.message_id not in have and d["id"] in mail_accounts.classify(m.sender, m.sender_name, m.subject, maps)["candidates"]:
                    have.add(m.message_id)
                    add(m.received_at or m.created_at, "email", m.subject or "(no subject)", "maybe this company: a person should confirm", None, ref_=m.message_id)
        # typed calls, notes and meetings
        for a in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == NOTE_FEATURE, AiSuggestionDB.reference == d["id"]).order_by(AiSuggestionDB.id.desc()).limit(500):
            data = a.input or {}
            k = str(data.get("kind") or "note")
            who = _first_name(a.created_by)
            add(data.get("when") or a.created_at, "call" if k == "call" else "note", f"{who} logged a {k}", _note_text(str(data.get("text") or ""), user)[:200], None, ref_=str(a.id))
        # calls: call summaries whose title or reference names the company
        for a in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == "call_summary").order_by(AiSuggestionDB.id.desc()).limit(1000):
            if key and (key in _canon_key(a.reference or "") or key in _canon_key(a.title or "")):
                add(a.created_at, "call", a.title or "Call", "call summary", None, ref_=str(a.id))
    events.sort(key=lambda e: e["at"] or "9999", reverse=True)                                      # newest first; items with no date (the reorder notes) stay at the top
    limit = max(1, min(int(limit), 200))
    return {"id": d["id"], "name": d["name"], "total": len(events), "count": len(events[:limit]), "events": events[:limit],
            "note": "Emails are matched by the company's known addresses, exactly (the people listed on its page). Another address at the same domain is not assumed to be this company. Amounts are for managers only."}
