"""Who to ask when someone cannot do a step themselves: the managers' and administrators' names, never an email address from a setting."""
from typing import Any, List

from app.config import settings


def _readable(name: Any) -> str:
    n = " ".join(str(name or "").split())
    return "" if (not n or "@" in n) else n


def manager_names(limit: int = 3) -> List[str]:
    """Names of the active managers and administrators from the staff list (administrators first); empty when there are none."""
    from app.core.database import SessionLocal
    from app.models.db_models import UserDB

    out: List[str] = []
    try:
        with SessionLocal() as db:
            for u in db.query(UserDB).filter(UserDB.role.in_(["ADMIN", "MANAGER"]), UserDB.is_active.is_(True)).order_by(UserDB.role, UserDB.full_name).limit(50):
                n = _readable(u.full_name)
                if n and n not in out:
                    out.append(n)
    except Exception:  # noqa: BLE001 - a name is a nicety
        return []
    return out[:max(1, limit)] if limit else out


def who_to_ask() -> str:
    """"Athish, Doug and Karissa": the people who can do it. From the staff list, else the owner's expected administrator names, else "a manager". Never an email address."""
    names = manager_names(3)
    if names:
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    expected = _readable(getattr(settings, "EXPECTED_ADMIN_NAMES", ""))
    return expected or "a manager"


def name_of(email: Any) -> str:
    """A person's name from the staff list; "" when unknown (never the address itself)."""
    from app.core.database import SessionLocal
    from app.models.db_models import UserDB

    try:
        with SessionLocal() as db:
            u = db.query(UserDB).filter(UserDB.email == str(email or "").strip().lower()).first()
            return _readable(u.full_name) if u else ""
    except Exception:  # noqa: BLE001
        return ""
