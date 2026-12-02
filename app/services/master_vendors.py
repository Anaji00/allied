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


def get(vendor: Any) -> Optional[Dict[str, str]]:
    """A vendor by its id (any case) or its whole name (any case, punctuation and company suffix ignored)."""
    key = str(vendor or "").strip().upper()
    if not key:
        return None
    r = rows()
    if key in r:
        return r[key]
    want = _norm(vendor)
    hits = [row for row in r.values() if want and _norm(row.get("vendor_name")) == want]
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
