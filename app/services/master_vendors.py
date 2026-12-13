"""The MASTER vendor list (master_vendors.csv) is the only source of a vendor's name, address, payment terms and email. This is the one place that reads it for those: it is re-read whenever the file's
modification time changes, so an edit shows without a restart. Nothing else keeps a copy of a vendor's contact details (the agent cache overlays this; draft recipients read this).
READ ONLY: this module never writes the file."""
import csv
import os
import re
import threading
from typing import Any, Dict, Optional

from app.config import settings

_lock = threading.Lock()
_cache: Dict[str, Any] = {"stamp": None, "rows": {}}


_ONE_ADDRESS = re.compile(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}")


def plain_address(value: Any) -> str:
    """ONE plain address (no spaces, commas, semicolons, brackets or line breaks; at most 254 characters, 64 before the @), else "". A cell that lists several addresses or holds anything else is not an address."""
    v = str(value or "").strip()
    return v if _ONE_ADDRESS.fullmatch(v) and len(v) <= 254 and len(v.split("@", 1)[0]) <= 64 else ""


def _norm(name: Any) -> str:
    from app.services.coordination import jobs

    return jobs.norm_name(str(name or ""))


def rows() -> Dict[str, Dict[str, str]]:
    """vendor id (UPPER CASE) -> its row, as in the file. Empty when the file is missing or unreadable."""
    path = settings.MASTER_VENDORS_PATH
    try:
        st = os.stat(path)
        stamp = (str(path), st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))          # an edit that keeps the same modification time still changes the size or the clock ticks
    except OSError:
        _cache["stamp"], _cache["rows"] = None, {}                                            # a missing or moved file is "unreadable", never a remembered old copy
        return {}
    with _lock:
        if _cache["stamp"] != stamp:
            found: Dict[str, Dict[str, str]] = {}
            try:
                with open(path, newline="", encoding="utf-8-sig") as fh:
                    for row in csv.DictReader(fh):
                        vid = str(row.get("vendor_id") or "").strip().upper()
                        if vid:
                            found[vid] = {k: str(v or "").strip() for k, v in row.items() if k}
            except (OSError, csv.Error, UnicodeDecodeError):
                return _cache["rows"] if _cache["stamp"] == stamp else {}
            _cache["stamp"], _cache["rows"] = stamp, found
        return _cache["rows"]


def is_internal(row_or_name: Any, vendor_id: Any = "") -> bool:
    """True for Allied's own stock and shop services (not a vendor anyone is asked for a price): the STOCK row, a name that starts with "Allied" (in any spelling/punctuation/lookalike), an address on Allied's own domain or subdomain, or a row that
    says it is internal. Such a row is never offered in a vendor pick list and never gets a price request."""
    row = row_or_name if isinstance(row_or_name, dict) else (get(row_or_name) or {"vendor_name": str(row_or_name or "")})
    vid = str(vendor_id or row.get("vendor_id") or "").strip().upper()
    raw_name = str(row.get("vendor_name") or row.get("name") or "").strip()
    norm_n = _norm(raw_name)
    first_word = norm_n.split()[0] if norm_n else ""
    note = str(row.get("po_special_instructions") or "").lower()
    dom = str(row.get("email") or "").rsplit("@", 1)[-1].strip().rstrip(".").lower()
    own = {d.strip().lower() for d in str(getattr(settings, "MAIL_OUR_DOMAINS", "") or "").replace(";", ",").split(",") if d.strip()} | {str(getattr(settings, "EMAIL_FROM", "") or "").rpartition("@")[2].lower()} - {""}
    own_domain = bool(dom and any(dom == d or dom.endswith("." + d) for d in own))
    return vid == "STOCK" or first_word == "allied" or "internal" in note or own_domain


_names: Dict[str, Any] = {"for": None, "index": {}}


def get(vendor: Any) -> Optional[Dict[str, str]]:
    """A vendor by its id (any case) or its whole name (any case, punctuation and company suffix ignored)."""
    key = str(vendor or "").strip().upper()
    if not key:
        return None
    r = rows()
    if key in r:
        return r[key]
    want = _norm(vendor)
    if _names["for"] is not r:                                         # the whole-name index is built once per loaded file, not once per question
        index: Dict[str, list] = {}
        for row in r.values():
            index.setdefault(_norm(row.get("vendor_name")), []).append(row)
        _names["for"], _names["index"] = r, index
    hits = _names["index"].get(want, []) if want else []
    return hits[0] if len(hits) == 1 else None


def email_for(vendor: Any) -> str:
    """The email the master list holds for this vendor, or "" (never a remembered or typed one)."""
    row = get(vendor)
    return plain_address(row.get("email")) if row else ""


def overlay(profile: Dict[str, Any], vendor_id: str) -> Dict[str, Any]:
    """A vendor profile with the master list's own fields laid over it: name, address, payment terms, phone and contact_email come ONLY from the master list ("" when it has none)."""
    row = get(vendor_id) or {}
    out = dict(profile)
    out.update({"vendor_id": str(vendor_id).upper(), "name": row.get("vendor_name") or out.get("name") or str(vendor_id).upper(), "address": row.get("vendor_address", ""),
                "payment_terms": row.get("payment_terms", ""), "phone": row.get("phone", ""), "contact_email": plain_address(row.get("email")), "po_special_instructions": row.get("po_special_instructions", "")})
    return out


_YES = {"yes", "y", "true", "1", "x"}


def starts_after_deposit(vendor: Any) -> bool:
    """True when the master list says this vendor does not start work until the deposit is paid (column `starts_after_deposit`: yes / true / 1). A blank or missing column, or an unknown vendor, is False."""
    row = get(vendor)
    return bool(row) and str(row.get("starts_after_deposit") or "").strip().lower() in _YES


def suggest(name: Any, limit: int = 5) -> list:
    """Vendors in the master list whose name looks like `name` (a shared first word, a close spelling, or the same web domain in the email), best first, so a screen can offer a picker
    when the typed name is not an exact match (for example "Zibo Works" and "Zibo Supereal"). Each is {vendor_id, vendor_name, email, reason}. Read only; the vendor-blind rules are unchanged."""
    import difflib

    want = _norm(name)
    raw = str(name or "").strip().lower()
    if not want:
        return []
    want_words = set(want.split())
    domain = raw.split("@", 1)[1] if "@" in raw else ""
    out = []
    for vid, row in rows().items():
        got = _norm(row.get("vendor_name"))
        if not got or is_internal(row, vid):
            continue
        if got == want:
            score, why = 1.0, "same name"
        else:
            ratio = difflib.SequenceMatcher(None, want, got).ratio()
            shared = want_words & set(got.split())
            em = str(row.get("email") or "").lower()
            if domain and em.endswith("@" + domain):
                score, why = 0.95, "same email domain"
            elif shared and next(iter(want.split()), "") == next(iter(got.split()), ""):
                score, why = max(0.7, ratio), "same first word"
            elif ratio >= 0.75:
                score, why = ratio, "close spelling"
            else:
                continue
        out.append((score, {"vendor_id": vid, "vendor_name": row.get("vendor_name", ""), "email": plain_address(row.get("email")), "reason": why}))
    out.sort(key=lambda t: (-t[0], t[1]["vendor_name"]))
    return [o for _, o in out[:max(1, min(int(limit or 5), 20))]]


def contacts(vendor: Any) -> list:
    """Everyone we can write to at this vendor, for an email picker: the master list's own address first (primary), then the people saved for the same company in the contacts book.
    Each is {email, name, role_note, source, primary}. The master list stays the authority for the main address; only a manager changes it. Read only."""
    from app.core.database import SessionLocal
    from app.models.db_models import VendorContactDB

    row = get(vendor)
    name = (row or {}).get("vendor_name") or str(vendor or "")
    want = _norm(name)
    out, seen = [], set()
    main = plain_address((row or {}).get("email"))
    if main:
        out.append({"email": main, "name": name, "role_note": "main address on the vendor list", "source": "master", "primary": True})
        seen.add(main.casefold())
    from app.services import contact_book

    if want and not contact_book.is_customer_name(name):                  # a customer's people are never offered as a vendor's
        is_known_vendor = contact_book.is_vendor_name(name)
        with SessionLocal() as db:
            for c in db.query(VendorContactDB).order_by(VendorContactDB.name):
                if _norm(c.company) != want or (not is_known_vendor and str(c.notes or "").startswith(contact_book.QUOTE_NOTE)):
                    continue
                e = plain_address(c.email)
                if e and e.casefold() not in seen:
                    seen.add(e.casefold())
                    out.append({"email": e, "name": c.name, "role_note": (c.notes or "")[:120], "source": "contacts", "primary": False})
    return out
