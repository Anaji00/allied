"""Mail to company: which company page a mail belongs to. READ-ONLY toward everything outside this app: it never sends, edits or files a mail in the mailbox, never creates or merges accounts, never writes to
monday or Sage. It only fills five columns on the app's own mail log row, and keeps the matches a person turned down.

Rules (by rule only, no AI, no guessing):
  matched  the sender's mail domain belongs to EXACTLY ONE account (a customer or vendor on the master lists, via its email addresses and the people on its page), the domain is not a public mail provider
           (gmail, outlook, yahoo ...) and not Allied's own, and the person has not said "not this company" about that pair.
  maybe    the domain is shared by several accounts (up to 3 are offered), or the company's name or a listed spelling (alias or family) appears as whole words in the sender's name or the subject.
  none     anything else, including every public-provider and Allied sender.
A manual link (a person chose it) is never changed by the matcher. A rejection (sender, account) is never suggested again."""
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import SessionLocal
from app.models.db_models import AliasTargetDB, CustomerAliasDB, CustomerFamilyDB, MailAccountRejectionDB, MailLogDB, VendorContactDB

_ADDR = re.compile(r"[A-Za-z0-9._%+'-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_TTL = 60.0
_cache: Dict[str, Any] = {"at": 0.0, "maps": None}


class MailAccountError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def clear_cache() -> None:
    _cache["maps"], _cache["at"] = None, 0.0


def _words(text: Any) -> str:
    from app.services.coordination import jobs

    return " " + jobs.norm_name(str(text or "")) + " "


def _build() -> Dict[str, Any]:
    """domain -> {account id: name}; name key -> account id; alias phrase -> account ids. Built from the master lists, the people on each page, and the listed spellings."""
    from app.services import accounts, contacts

    names: Dict[str, Tuple[str, str]] = {}                                   # canon key -> (account id, name)
    domains: Dict[str, Dict[str, str]] = {}
    own = accounts._own_domains()

    def add_domain(email: Any, aid: str, name: str) -> None:
        d = str(email or "").strip().lower().rsplit("@", 1)[-1] if "@" in str(email or "") else ""
        if d and d not in own and not accounts._is_public(d):
            domains.setdefault(d, {})[aid] = name

    for kind in ("customer", "vendor"):
        for r in contacts.listing(kind, limit=1000)["items"]:
            aid = accounts.account_id(kind, r["ref"])
            key = accounts._canon_key(r["name"])
            names.setdefault(key, (aid, r["name"]))
            for e in (r.get("email"), r.get("quote_email"), r.get("shipping_email")):
                add_domain(e, aid, r["name"])
    with SessionLocal() as db:
        for c in db.query(VendorContactDB).filter(VendorContactDB.company.isnot(None), VendorContactDB.email.isnot(None)).limit(5000):
            hit = names.get(accounts._canon_key(c.company))
            if hit:
                add_domain(c.email, hit[0], hit[1])
        phrases: Dict[str, set] = {}
        for a in db.query(CustomerAliasDB).all():
            hit = names.get(accounts._canon_key(a.canonical))
            if hit and len(_words(a.alias).strip()) >= 4:
                phrases.setdefault(_words(a.alias), set()).add(hit[0])
        for t in db.query(AliasTargetDB).all():
            fam = db.get(CustomerFamilyDB, t.family_id)
            hit = names.get(accounts._canon_key(fam.company)) if fam else None
            if hit and len(str(t.alias_norm or "")) >= 4:
                phrases.setdefault(" " + str(t.alias_norm) + " ", set()).add(hit[0])
    for key, (aid, name) in names.items():                                   # a company's own name, as whole words, is an alias of itself
        if len(key) >= 4:
            phrases.setdefault(" " + key + " ", set()).add(aid)
    return {"domains": domains, "names": {aid: nm for aid, nm in names.values()}, "phrases": phrases, "own": own}


def _maps() -> Dict[str, Any]:
    if _cache["maps"] is None or time.time() - _cache["at"] > _TTL:
        _cache["maps"], _cache["at"] = _build(), time.time()
    return _cache["maps"]


_WHOLE = re.compile(r"[A-Za-z0-9._%+'-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")


def _sender_address(sender: Any) -> str:
    """The address part of a sender header, and only that: a display name that holds another address ("ceo@acme.com" <attacker@evil.test>) never wins, and junk after the top-level domain makes it no address."""
    from email.utils import parseaddr

    text = str(sender or "")[:1000]
    bracket = re.findall(r"<([^<>]*)>", text)
    addr = (bracket[-1] if bracket else parseaddr(text)[1]).strip().strip(".").lower()                       # an address in angle brackets is THE address; the display name beside it is only a name
    if not addr and "@" in text and "<" not in text and " " not in text.strip():
        addr = text.strip().strip(".").lower()
    return addr if _WHOLE.fullmatch(addr) else ""


def _sender_domain(sender: Any) -> str:
    addr = _sender_address(sender)
    return addr.rsplit("@", 1)[1] if addr else ""


def _rejected(sender: str) -> set:
    if not sender:
        return set()
    with SessionLocal() as db:
        return {a for (a,) in db.query(MailAccountRejectionDB.account_id).filter(MailAccountRejectionDB.sender == sender)}


def classify(sender: Any, sender_name: Any, subject: Any, maps: Optional[Dict[str, Any]] = None, rejected: Optional[set] = None) -> Dict[str, Any]:
    """{match: matched|maybe|none, by: domain|alias|None, candidates: [account id], account_id}. Pure rules over the maps."""
    from app.services import accounts

    maps = maps or _maps()
    addr = _sender_address(sender)
    rej = rejected if rejected is not None else _rejected(addr)
    dom = _sender_domain(sender)
    none = {"match": "none", "by": None, "candidates": [], "account_id": None}
    if not dom or dom in maps["own"] or accounts._is_public(dom):
        return none                                                           # no sender, Allied's own, or a public provider: never matched
    owners = maps["domains"].get(dom) or {}
    if len(owners) == 1:
        aid = next(iter(owners))
        return none if aid in rej else {"match": "matched", "by": "domain", "candidates": [aid], "account_id": aid}
    if len(owners) > 1:
        cands = [a for a in owners if a not in rej][:3]
        return {"match": "maybe", "by": "domain", "candidates": cands, "account_id": None} if cands else none
    hay = _words(f"{sender_name or ''} {subject or ''}")
    hits: List[str] = []
    for phrase, ids in maps["phrases"].items():
        if phrase in hay:
            for a in sorted(ids):
                if a not in rej and a not in hits:
                    hits.append(a)
    return {"match": "maybe", "by": "alias", "candidates": hits[:3], "account_id": None} if hits else none


def assign(row: MailLogDB, maps: Optional[Dict[str, Any]] = None) -> bool:
    """Fill the match columns of one mail row, unless a person linked it by hand. True when the row changed."""
    if row.matched_by == "manual" or row.direction == "internal":
        return False
    res = classify(row.sender, row.sender_name, row.subject, maps)
    new = (res["account_id"], res["match"], res["by"])
    if (row.account_id, row.account_match, row.matched_by) == new:
        return False
    row.account_id, row.account_match, row.matched_by = new
    row.matched_at = datetime.now(timezone.utc)
    row.linked_by = None
    return True


def assign_on_write(message_id: str) -> None:
    """Called right after a mail is logged. Never raises: a matching problem must not stop mail from being logged."""
    try:
        with SessionLocal() as db:
            row = db.query(MailLogDB).filter(MailLogDB.message_id == message_id[:512]).first()
            if row is not None and assign(row):
                db.commit()
    except Exception:  # noqa: BLE001
        pass


def relink(dry_run: bool = True, limit: int = 20000) -> Dict[str, Any]:
    """Run the matcher over the mail log. A dry run changes nothing and returns the counts it would produce. Manual links are never touched."""
    maps = _build()
    _cache["maps"], _cache["at"] = maps, time.time()
    counts = {"matched": 0, "maybe": 0, "none": 0, "skipped_manual": 0, "skipped_internal": 0, "would_change": 0}
    with SessionLocal() as db:
        for row in db.query(MailLogDB).order_by(MailLogDB.id.desc()).limit(max(1, min(int(limit), 100000))):
            if row.matched_by == "manual":
                counts["skipped_manual"] += 1
                continue
            if row.direction == "internal":
                counts["skipped_internal"] += 1
                continue
            res = classify(row.sender, row.sender_name, row.subject, maps)
            counts[res["match"]] += 1
            if (row.account_id, row.account_match, row.matched_by) != (res["account_id"], res["match"], res["by"]):
                counts["would_change"] += 1
                if not dry_run:
                    assign(row, maps)
        if not dry_run:
            db.commit()
    return {"dry_run": bool(dry_run), **counts}


# ------------------------------------------------------------------------------------------ one mail

def _row(db, mail_id: int) -> MailLogDB:
    row = db.get(MailLogDB, int(mail_id))
    if row is None:
        raise MailAccountError(404, "There is no such email.")
    return row


def view(row: MailLogDB, maps: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{account: {id, name}|None, account_match, matched_by, candidates: [{id, name}]} for one mail row."""
    maps = maps or _maps()
    names = maps["names"]
    cands: List[str] = []
    if row.account_match == "maybe" and row.matched_by != "manual":
        cands = classify(row.sender, row.sender_name, row.subject, maps)["candidates"]
    return {"account": ({"id": row.account_id, "name": names.get(row.account_id) or row.account_id} if row.account_id else None),
            "account_match": row.account_match or "none", "matched_by": row.matched_by, "candidates": [{"id": c, "name": names.get(c) or c} for c in cands]}


def link(mail_id: int, account_id: str, remember: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import accounts

    manager = str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")
    if remember and not manager:
        raise MailAccountError(403, "Only a manager can add this sender to the company so that its mail is matched automatically.")
    kind, _, ref = str(account_id or "").partition(":")
    try:
        acct = accounts._find(kind, ref)
    except accounts.AccountError:
        raise MailAccountError(404, "There is no such company.")
    if kind not in ("customer", "vendor"):
        raise MailAccountError(422, "Link a mail to a customer or a vendor.")
    aid = accounts.account_id(kind, acct["ref"])
    with SessionLocal() as db:
        row = _row(db, mail_id)
        row.account_id, row.account_match, row.matched_by, row.linked_by, row.matched_at = aid, "matched", "manual", user.get("email"), datetime.now(timezone.utc)
        addr = _sender_address(row.sender)
        if remember and addr and _sender_domain(row.sender) not in _maps()["own"]:
            known = db.query(VendorContactDB).filter(VendorContactDB.company == acct["name"], VendorContactDB.email == addr).first()
            if known is None:
                db.add(VendorContactDB(name=(row.sender_name or addr)[:256], company=acct["name"][:256], email=addr, notes=f"Added from an email link by {user.get('email')}"[:500], created_by=user.get("email")))
        db.commit()
    if remember:
        clear_cache()
    with SessionLocal() as db:
        return view(_row(db, mail_id))


def unlink(mail_id: int, remember_rejection: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _row(db, mail_id)
        addr = _sender_address(row.sender)
        reject = [row.account_id] if row.account_id else classify(row.sender, row.sender_name, row.subject, rejected=set())["candidates"]
        if remember_rejection and addr:
            for aid in reject:
                if aid and not db.query(MailAccountRejectionDB).filter_by(sender=addr, account_id=aid).first():
                    db.add(MailAccountRejectionDB(sender=addr, account_id=aid, rejected_by=user.get("email")))
        row.account_id, row.account_match, row.matched_by, row.linked_by, row.matched_at = None, "none", None, user.get("email"), datetime.now(timezone.utc)
        db.commit()
    with SessionLocal() as db:
        return view(_row(db, mail_id))
