"""Bring staff in from a pasted list, as LOGIN accounts: name, work email, role. A preview first; only a second call with commit=true creates anything.

Rules (the same ones the one-at-a-time administrator route already has, plus these):
  - a person who already has an account (or appears twice in the list) is refused, never changed;
  - a manager may bring in VIEWER and OPERATOR accounts; MANAGER and ADMIN accounts need an administrator (the owner's expected number of administrators is a setting, EXPECTED_ADMIN_COUNT, and any more is warned about);
  - NO PASSWORD is ever shown or stored in plain text: each new account gets a random password that is hashed at once and never kept, so nobody can sign in until an administrator sets a first password
    (PATCH /auth/users/{email}). Nothing is emailed or texted to anyone.
This is separate from "Bring in people from a list" for ALERTS (staff contacts): that only lists who gets told and creates no login. Both read lines with the same name-and-email reader (staff_paste.parse)."""
import csv
import io
import re
import secrets
import threading
from typing import Any, Dict, List

from app.config import settings
from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.core.security import VALID_ROLES, hash_password
from app.models.db_models import UserDB
from sqlalchemy.exc import IntegrityError

from app.services import staff_paste

MAX_ROWS = 100
MAX_TEXT = 200_000
_LOCK = threading.Lock()
_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
MANAGER_MAY_ADD = ("VIEWER", "OPERATOR")


def _rows(text: str) -> List[Dict[str, Any]]:
    """name, email, role per line: a CSV (a header row `name,email,role` is optional) or a line like `Dana Buyer <dana@x.com>, operator`."""
    out: List[Dict[str, Any]] = []
    lines = [ln[:2000] for ln in str(text or "")[:MAX_TEXT].splitlines() if ln.strip()]               # a pasted blob is cut: no line is read past 2,000 characters
    if lines and re.match(r"(?i)^\s*name\s*[,;\t]\s*e-?mail", lines[0]):
        lines = lines[1:]
    for n, ln in enumerate(lines[:MAX_ROWS], start=1):
        try:
            cells = [c.strip() for c in next(csv.reader(io.StringIO(ln), delimiter="\t" if "\t" in ln else ","))]
        except (csv.Error, StopIteration):
            out.append({"line": n, "name": "", "email": "", "role": ""})
            continue
        if len(cells) >= 3 and _EMAIL.match(cells[1]):
            name, email, role = cells[0], cells[1].lower(), cells[2].upper()
        else:                                                                       # a looser line: the shared reader finds the name and the address; the last cell is the role
            role = cells[-1].upper() if len(cells) >= 2 and cells[-1].upper() in VALID_ROLES else ""
            parsed = staff_paste.parse(ln.rsplit(",", 1)[0] if role else ln)
            got = parsed[0] if parsed else {"name": None, "email": None}
            name, email = got.get("name"), got.get("email")
        out.append({"line": n, "name": " ".join(str(name or "").split())[:120], "email": str(email or "").lower(), "role": role})
    if len(lines) > MAX_ROWS:
        out.append({"line": MAX_ROWS + 1, "name": "", "email": "", "role": "", "overflow": True})
    return out


def run(text: Any, commit: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:                                                      # one commit at a time: two managers pressing at once make each account once
        return _run(text, commit, user)


def _run(text: Any, commit: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    is_admin = str(user.get("role") or "").upper() == "ADMIN"
    rows = _rows(text if isinstance(text, str) else "")
    new: List[Dict[str, Any]] = []
    refused: List[Dict[str, Any]] = []
    seen = set()
    with SessionLocal() as db:
        existing_admins = db.query(UserDB).filter(UserDB.role == "ADMIN", UserDB.is_active.is_(True)).count()
        for r in rows:
            def refuse(why: str, r=r):
                refused.append({"line": r["line"], "name": r.get("name") or None, "email": r.get("email") or None, "role": r.get("role") or None, "why": why})
            if r.get("overflow"):
                refuse(f"Only the first {MAX_ROWS} people are read; send the rest separately.")
            elif not _EMAIL.match(r["email"]) or not staff_paste.valid_address(r["email"]):
                refuse("There is no valid work email on this line.")
            elif not r["name"] or "@" in r["name"]:
                refuse("There is no name on this line.")
            elif r["role"] not in VALID_ROLES:
                refuse("The role must be one of: " + ", ".join(VALID_ROLES) + ".")
            elif r["email"] in seen:
                refuse("This address is listed twice in what you pasted.")
            elif db.query(UserDB).filter(UserDB.email == r["email"]).first() is not None:
                seen.add(r["email"])
                refuse("This person already has an account. It is never changed here.")
            elif r["role"] == "ADMIN" and not is_admin:
                refuse("Only an administrator can bring in an administrator.")
            elif r["role"] == "MANAGER" and not is_admin:
                refuse("Only an administrator can bring in a manager. A manager can bring in viewers and operators.")
            else:
                seen.add(r["email"])
                new.append({"line": r["line"], "name": r["name"], "email": r["email"], "role": r["role"]})
        warnings: List[str] = []
        admins_after = existing_admins + sum(1 for p in new if p["role"] == "ADMIN")
        expected = max(1, int(settings.EXPECTED_ADMIN_COUNT))
        if admins_after > expected:
            who = f" ({settings.EXPECTED_ADMIN_NAMES.strip()})" if (settings.EXPECTED_ADMIN_NAMES or "").strip() else ""
            warnings.append(f"This would leave {admins_after} administrators; the owner expects {expected}{who}. Check each administrator row.")
        created: List[Dict[str, Any]] = []
        if commit and new:
            for p in new:
                try:
                    with db.begin_nested():
                        db.add(UserDB(email=p["email"], hashed_password=hash_password(secrets.token_urlsafe(32)), full_name=p["name"], role=p["role"], facility="HQ", is_active=True))
                    created.append({"email": p["email"], "name": p["name"], "role": p["role"]})
                except IntegrityError:                               # an account was made for this address a moment ago: refused, never changed
                    refused.append({"line": p["line"], "name": p["name"], "email": p["email"], "role": p["role"], "why": "This person already has an account. It is never changed here."})
            db.commit()
    for c in created:
        audit_log(action="STAFF_ACCOUNT_IMPORTED", resource_type="USER", resource_id=c["email"], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{c['role']} account made from a pasted list; no password set")
    done = bool(created)
    return {"committed": done, "new": new, "created": created, "refused": refused, "warnings": warnings, "admins_after": admins_after, "passwords_set": False,
            "message": (f"{len(created)} account(s) made. None can sign in yet: an administrator sets each person's first password. " if done else
                        (f"{len(new)} account(s) would be made; refused rows are never changed. Send again with commit=true to make them. " if new else "Nobody new to make. ")) + "Nothing was sent to anyone."}
