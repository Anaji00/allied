"""Account safety: a forced password change on first sign-in, an administrator's one-time temporary password (shown once, never emailed, expires), an idle-timeout setting, who is signed in, and
sign everyone out. State lives in the existing ai_suggestions table (no new tables): feature "pw_flag" per person and feature "account_policy" for the settings. Two-factor sign-in is design only."""
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import AiSuggestionDB, RefreshStateDB, UserDB

FLAG = "pw_flag"
POLICY = "account_policy"
TEMP_HOURS = 24
IDLE_RANGE = (5, 1440)
ALLOWED_WHILE_FLAGGED = ("/auth/change-password", "/auth/logout", "/auth/profile", "/auth/refresh")


class SafetyError(ValueError):
    pass


def _key(email: str) -> str:
    return (email or "").strip().lower()


def _aware(d: Any) -> Optional[datetime]:
    if not isinstance(d, datetime):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ----------------------------------------------------------------------------- the flag: must change the password

_flag_lock = threading.Lock()
_flag_cache: Dict[str, tuple] = {}
_ALLOWED_EXACT = frozenset({"/api/v1/me", "/me", *("/api/v1" + a for a in ALLOWED_WHILE_FLAGGED), *ALLOWED_WHILE_FLAGGED})


def _flag_row(db, email: str) -> Optional[AiSuggestionDB]:
    return db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FLAG, AiSuggestionDB.reference == _key(email), AiSuggestionDB.status == "SUGGESTED").order_by(AiSuggestionDB.id.desc()).first()


def flag(email: str) -> Optional[Dict[str, Any]]:
    """{expires_at, temporary} when this person must change their password before doing anything else; else None. Read at most every 5 seconds per person."""
    k, now = _key(email), time.monotonic()
    with _flag_lock:
        hit = _flag_cache.get(k)
        if hit and now - hit[0] < 5:
            return hit[1]
    with SessionLocal() as db:
        row = _flag_row(db, k)
        found = dict(row.input or {}) if row is not None else None
    with _flag_lock:
        if len(_flag_cache) >= 2000:
            _flag_cache.clear()
        _flag_cache[k] = (now, found)
    return found


def require_change(email: str, temporary: bool, by: str, hours: int = TEMP_HOURS) -> None:
    k = _key(email)
    with SessionLocal() as db:
        for r in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FLAG, AiSuggestionDB.reference == k, AiSuggestionDB.status == "SUGGESTED"):
            r.status = "SUPERSEDED"
        exp = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat() if temporary else None
        db.add(AiSuggestionDB(feature=FLAG, status="SUGGESTED", title="Must change password", reference=k, provider="manual", needs_review=False,
                              input={"temporary": temporary, "expires_at": exp, "set_by": by}, created_by=by))
        db.commit()
    with _flag_lock:
        _flag_cache.pop(k, None)


def clear(email: str) -> None:
    k = _key(email)
    with SessionLocal() as db:
        n = 0
        for r in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FLAG, AiSuggestionDB.reference == k, AiSuggestionDB.status == "SUGGESTED"):
            r.status = "INFO"
            n += 1
        if n:
            db.commit()
    with _flag_lock:
        _flag_cache.pop(k, None)


def temp_expired(email: str) -> bool:
    f = flag(email)
    if not f or not f.get("temporary") or not f.get("expires_at"):
        return False
    try:
        return datetime.fromisoformat(f["expires_at"]) < datetime.now(timezone.utc)
    except ValueError:
        return False


def blocks(email: str, path: str) -> bool:
    """True when this request must be refused because the person has to change their password first."""
    if not flag(email):
        return False
    p = str(path).split("?", 1)[0].rstrip("/")
    return p not in _ALLOWED_EXACT             # GET /me stays open so the screen can say who is signed in and send them to choose a password


# ----------------------------------------------------------------------------- the administrator's reset

def _temp_password() -> str:
    # 16 characters from an unambiguous alphabet, with a digit and a symbol so the usual strength rules pass
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    core = "".join(secrets.choice(alphabet) for _ in range(14))
    return f"{core[:7]}-{secrets.choice('23456789')}{core[7:]}!"


def reset_password(email: str, admin: Dict[str, Any]) -> Dict[str, Any]:
    from app.core import login_guard, refresh_state
    from app.core.security import forget_account, hash_password

    k = _key(email)
    temp = _temp_password()
    by = _key(admin.get("email", ""))
    exp = (datetime.now(timezone.utc) + timedelta(hours=TEMP_HOURS)).isoformat()
    with SessionLocal() as db:
        u = db.query(UserDB).filter(UserDB.email == k).first()
        if u is None:
            raise LookupError("No such account.")
        if login_guard.password_problem(temp, None):                      # never hand out something our own rules refuse
            temp = _temp_password() + "Aa1"
        u.hashed_password = hash_password(temp)
        for r in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FLAG, AiSuggestionDB.reference == k, AiSuggestionDB.status == "SUGGESTED"):
            r.status = "SUPERSEDED"
        db.add(AiSuggestionDB(feature=FLAG, status="SUGGESTED", title="Must change password", reference=k, provider="manual", needs_review=False,
                              input={"temporary": True, "expires_at": exp, "set_by": by}, created_by=by))
        db.commit()
    with _flag_lock:
        _flag_cache.pop(k, None)
    forget_account(k)
    refresh_state.end_sessions(k, exact=True)
    audit_log(action="PASSWORD_RESET_BY_ADMIN", resource_type="USER", resource_id=k, actor_email=admin.get("email", ""), actor_role=admin.get("role", ""),
              detail="temporary password issued (shown once to the administrator, not emailed)")
    return {"email": k, "temporary_password": temp, "expires_at": exp, "shown_once": True, "emailed": False,
            "message": f"Give this to {k} yourself. It is shown only now, is not emailed, works for {TEMP_HOURS} hours, and they must choose their own password at first sign-in."}


# ----------------------------------------------------------------------------- settings: the idle timeout

def _policy_row(db) -> Optional[AiSuggestionDB]:
    return db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == POLICY, AiSuggestionDB.status == "INFO").order_by(AiSuggestionDB.id.desc()).first()


def load_policy() -> None:
    """Applies the saved idle timeout (called at start-up)."""
    try:
        with SessionLocal() as db:
            row = _policy_row(db)
            minutes = (row.input or {}).get("idle_minutes") if row is not None else None
        if isinstance(minutes, int):
            settings.MANAGER_IDLE_MINUTES = minutes
    except Exception:  # noqa: BLE001 - a missing table at start-up must not stop the app
        pass


def policy() -> Dict[str, Any]:
    return {"idle_minutes": int(settings.MANAGER_IDLE_MINUTES or 0), "applies_to": "managers and administrators", "allowed": {"off": 0, "min": IDLE_RANGE[0], "max": IDLE_RANGE[1]},
            "temp_password_hours": TEMP_HOURS, "two_factor": "design only (see /admin/two-factor-design); not switched on"}


def set_idle(minutes: int, admin: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not (minutes == 0 or IDLE_RANGE[0] <= minutes <= IDLE_RANGE[1]):
        raise SafetyError(f"Use 0 (off) or {IDLE_RANGE[0]} to {IDLE_RANGE[1]} minutes.")
    with SessionLocal() as db:
        for r in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == POLICY, AiSuggestionDB.status == "INFO"):
            r.status = "SUPERSEDED"
        db.add(AiSuggestionDB(feature=POLICY, status="INFO", title="Idle timeout", provider="manual", needs_review=False, input={"idle_minutes": minutes, "by": admin.get("email", "")},
                              created_by=admin.get("email", "")))
        db.commit()
    settings.MANAGER_IDLE_MINUTES = minutes
    audit_log(action="IDLE_TIMEOUT_SET", resource_type="SETTING", resource_id="idle_minutes", actor_email=admin.get("email", ""), actor_role=admin.get("role", ""), detail=f"{minutes} minutes")
    return policy()


# ----------------------------------------------------------------------------- who is signed in

def sessions() -> Dict[str, Any]:
    """Everyone with a live refresh token that has not been ended, with when it was last renewed and when it runs out. Never shows a token."""
    now = time.time()
    names = {}
    with SessionLocal() as db:
        for u in db.query(UserDB):
            names[_key(u.email)] = (u.full_name, u.role)
        rows = db.query(RefreshStateDB).all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        if not r.latest_jti or not r.latest_exp or r.latest_exp <= now:
            continue
        n = names.get(_key(r.user_email), (r.user_email, ""))
        out.append({"email": r.user_email, "name": n[0], "role": n[1], "last_renewed": datetime.fromtimestamp(r.updated_at, tz=timezone.utc).isoformat() if r.updated_at else None,
                    "expires": datetime.fromtimestamp(r.latest_exp, tz=timezone.utc).isoformat()})
    out.sort(key=lambda x: x["last_renewed"] or "", reverse=True)
    return {"count": len(out), "items": out, "note": "A person counts as signed in while their sign-in has not run out and has not been ended."}


def sign_everyone_out(admin: Dict[str, Any], include_me: bool = False) -> Dict[str, Any]:
    from app.core import refresh_state

    me = _key(admin.get("email", ""))
    with SessionLocal() as db:
        people = [_key(u.email) for u in db.query(UserDB)]
    n = 0
    for p in people:
        if p == me and not include_me:
            continue
        refresh_state.end_sessions(p, exact=True)
        n += 1
    audit_log(action="SIGN_EVERYONE_OUT", resource_type="USER", resource_id="*", actor_email=admin.get("email", ""), actor_role=admin.get("role", ""), detail=f"{n} people; me={'yes' if include_me else 'no'}")
    return {"signed_out": n, "included_you": include_me, "message": "Everyone has to sign in again." if include_me else "Everyone else has to sign in again. You stay signed in."}


TWO_FACTOR_DESIGN = {
    "status": "design only: nothing here is switched on",
    "goal": "A stolen or guessed password alone is not enough to sign in as a manager or administrator.",
    "plan": [
        "Authenticator app codes (TOTP, RFC 6238) first: no texts, no email codes, nothing sent to a phone number we hold.",
        "A secret per person, kept encrypted with the app's own key, shown once as a QR code when they turn it on.",
        "Ten one-time recovery codes shown once; an administrator can switch a person's second step off after checking who they are, and that is audited.",
        "Required for managers and administrators; optional for operators; viewers do not need it.",
        "Sign-in becomes two steps: password, then code. The access token is only issued after both. A wrong code counts toward the same lock-out as a wrong password.",
        "Needs one new table (secret, enabled, recovery code hashes). It is not built, because schema changes wait for the owner's go-ahead.",
    ],
    "decisions_for_the_owner": ["Who must use it (managers and administrators only, or everyone)?", "Who may switch it off for a person who lost their phone?"],
}
