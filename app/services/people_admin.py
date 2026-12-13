"""Add one person, and optionally make them an alert contact, in one call; and change one person's alert channels. Manager only, audited, nothing is sent to anyone and no login account is made.
"Also tell them about late work" means: they are on the daily summary (the message that lists what is late), by email. The server-wide channels (email, phone push, text) are switched on in the server's
settings, not here: this only chooses, per person, which of the switched-on channels reach them."""
import re
from typing import Any, Dict, List, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import StaffContactDB

_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+\d{8,15}")
CHANNELS = ("email", "sms", "push")


class PeopleError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _clean_email(value: Any) -> str:
    e = str(value or "").strip().lower()
    if not _EMAIL.fullmatch(e) or len(e) > 254 or len(e.split("@", 1)[0]) > 64:
        raise PeopleError("Give one real email address.")
    return e


def _clean_channels(value: Any, phone: Optional[str]) -> List[str]:
    if not isinstance(value, list) or not value:
        raise PeopleError("Choose at least one channel: " + ", ".join(CHANNELS) + ".")
    ch = [str(c).lower() for c in dict.fromkeys(value)]
    bad = [c for c in ch if c not in CHANNELS]
    if bad:
        raise PeopleError(f"Unknown channel {bad[0][:20]}. Channels are: {', '.join(CHANNELS)}.")
    if "sms" in ch and not phone:
        raise PeopleError("A text needs a phone number first (like +12055550100).")
    return ch


def add_person(body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """{name, email, phone?, tell_about_late_work?}. A new person is added; someone already listed gets only the fields sent."""
    from app.services.coordination import notify

    email = _clean_email(body.get("email"))
    name = " ".join(str(body.get("name") or "").split())[:120]
    if not name:
        raise PeopleError("Give the person's name.")
    phone = str(body.get("phone") or "").strip() or None
    if phone and not _PHONE.fullmatch(phone):
        raise PeopleError("Write the phone like +12055550100.")
    flag = body.get("tell_about_late_work")
    if flag is not None and not isinstance(flag, bool):
        raise PeopleError("tell_about_late_work must be true or false.")
    with SessionLocal() as db:
        row = db.get(StaffContactDB, email)
        created = row is None
        if created:
            row = StaffContactDB(email=email, name=name, role_tag="staff", phone=phone, channels=["email"], daily_summary=bool(flag), active=True)
            db.add(row)
        else:
            row.name = name or row.name
            if phone:
                row.phone = phone
            if flag is not None:
                row.daily_summary = flag
            row.active = True
        db.commit()
        out = {"email": email, "name": row.name, "phone": row.phone, "channels": list(row.channels or ["email"]), "tell_about_late_work": bool(row.daily_summary), "created": created}
    notify.forget_contacts()
    audit_log(action="STAFF_PERSON_ADDED" if created else "STAFF_PERSON_UPDATED", resource_type="STAFF_CONTACT", resource_id=email[:60], actor_email=user.get("email", ""), actor_role=user.get("role", ""),
              detail=f"late-work summary {'on' if out['tell_about_late_work'] else 'off'}")
    out["message"] = ("Added. " if created else "Updated. ") + ("They will get the daily summary of late work. " if out["tell_about_late_work"] else "") + "Nothing was sent to them and no login was made."
    return out


def set_channels(email: str, body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """{channels?: [email, sms, push], phone?, tell_about_late_work?} for one listed person."""
    from app.services.coordination import notify

    email = _clean_email(email)
    with SessionLocal() as db:
        row = db.get(StaffContactDB, email)
        if row is None:
            raise PeopleError("That person is not on the contact list. Add them first.", 404)
        phone = str(body["phone"]).strip() or None if "phone" in body else row.phone
        if phone and not _PHONE.fullmatch(phone):
            raise PeopleError("Write the phone like +12055550100.")
        channels = _clean_channels(body["channels"], phone) if "channels" in body else _clean_channels(list(row.channels or ["email"]), phone)
        if "tell_about_late_work" in body:
            if not isinstance(body["tell_about_late_work"], bool):
                raise PeopleError("tell_about_late_work must be true or false.")
            row.daily_summary = body["tell_about_late_work"]
        row.channels, row.phone = channels, phone
        db.commit()
        out = {"email": email, "name": row.name, "phone": row.phone, "channels": channels, "tell_about_late_work": bool(row.daily_summary)}
    notify.forget_contacts()
    status = notify.channel_status()
    off = [c for c in channels if (c == "email" and not (status.get("email") or {}).get("on", True)) or (c in ("sms", "push") and not (status.get(c) or {}).get("on"))]
    audit_log(action="STAFF_CHANNELS_CHANGED", resource_type="STAFF_CONTACT", resource_id=email[:60], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=",".join(channels))
    out["not_switched_on"] = off
    out["message"] = "Saved." + (f" Not switched on for the whole server yet: {', '.join(off)}." if off else "")
    return out
