"""Paste a list of people into the staff contact list (who gets alerts and who owner names are matched to). A preview first; only a second call with commit=true saves anything, and then ONLY people who are not
on the list yet: an existing person is never changed. No email or text is sent to anyone, and no login account is created (accounts are made one at a time by an administrator)."""
import re
from typing import Any, Dict, List

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import StaffContactDB

MAX_LINES = 200
_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+\d{8,15}")


def parse(text: str) -> List[Dict[str, Any]]:
    """One row per non-empty line: {line, name, email, phone, problem}. Understands 'Name <a@b.com>', 'Name, a@b.com', 'a@b.com, Name', 'Name - a@b.com' and a bare address; a +12055550100 style phone is kept."""
    rows: List[Dict[str, Any]] = []
    for n, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if len(rows) >= MAX_LINES:
            rows.append({"line": n, "name": None, "email": None, "phone": None, "problem": f"Only the first {MAX_LINES} lines are read; paste the rest separately."})
            break
        emails = _EMAIL.findall(line)
        phones = _PHONE.findall(line)
        row = {"line": n, "name": None, "email": None, "phone": phones[0] if phones else None, "problem": None}
        if len(emails) != 1:
            row["problem"] = "No email address on this line." if not emails else "More than one email address on this line: put one person on each line."
            rows.append(row)
            continue
        email = emails[0].lower()
        name = line.replace(emails[0], " ")
        for ph in phones:
            name = name.replace(ph, " ")
        name = re.sub(r"[<>(),;|:\-]+", " ", name)
        name = " ".join(name.split())[:120]
        row.update({"email": email, "name": name or email.split("@")[0].replace(".", " ").title()})
        rows.append(row)
    return rows


def paste(text: Any, commit: bool, user: Dict[str, Any]) -> Dict[str, Any]:
    rows = parse(text if isinstance(text, str) else "")
    if not rows:
        return {"committed": False, "new": [], "already_listed": [], "problems": [], "message": "Paste one person per line, for example: Dana Buyer <dana@company.com>."}
    new: List[Dict[str, Any]] = []
    existing: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    seen = set()
    with SessionLocal() as db:
        for r in rows:
            if r["problem"]:
                problems.append({"line": r["line"], "problem": r["problem"]})
            elif r["email"] in seen:
                problems.append({"line": r["line"], "problem": "This address is listed twice in what you pasted."})
            elif db.get(StaffContactDB, r["email"]) is not None:
                seen.add(r["email"])
                existing.append({"line": r["line"], "email": r["email"], "name": r["name"]})
            else:
                seen.add(r["email"])
                new.append({"line": r["line"], "email": r["email"], "name": r["name"], "phone": r["phone"]})
        if commit and new:
            for p in new:
                db.add(StaffContactDB(email=p["email"], name=p["name"], role_tag="staff", phone=p["phone"], channels=["email"], daily_summary=False, active=True))
            db.commit()
    if commit and new:
        from app.services.coordination import notify

        notify.forget_contacts()
        audit_log(action="STAFF_CONTACTS_PASTED", resource_type="STAFF_CONTACT", resource_id=str(len(new)), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{len(new)} added")
    saved = bool(commit and new)
    return {"committed": saved, "new": new, "already_listed": existing, "problems": problems,
            "message": (f"{len(new)} person(s) added." if saved else (f"{len(new)} new person(s) would be added; people already listed are never changed. Send again with commit=true to save." if new else "Nobody new to add.")) + " Nothing was sent to anyone."}
