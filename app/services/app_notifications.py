"""In-app notifications for one person: hand-offs, approvals waiting, replies that arrived on my requests, and changes to jobs I follow. Computed from what exists, de-duplicated by key, role-filtered
(approvals only for managers and administrators; no amounts in any line). Read state is kept per person in the existing ai_suggestions table. Nothing is emailed, texted or pushed."""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from app.core.database import SessionLocal
from app.models.db_models import AiSuggestionDB, MailLogDB, RfqDB

FEATURE = "notif_read"


def _me(user: Dict[str, Any]) -> str:
    return (user.get("email") or "").strip().lower()


def _read_state(db, email: str) -> Dict[str, Any]:
    keys, before = set(), None
    for r in db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FEATURE, AiSuggestionDB.reference == email).order_by(AiSuggestionDB.id):
        d = r.input or {}
        keys |= set(d.get("keys") or [])
        if d.get("all_before"):
            before = max(before or d["all_before"], d["all_before"])
    return {"keys": keys, "before": before}


def _candidates(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    email = _me(user)
    role = str(user.get("role") or "VIEWER").upper()
    out: List[Dict[str, Any]] = []
    if role == "VIEWER" or not email:
        return out
    from app.services import follow, handoffs

    for h in handoffs.for_me(user, unread_only=False, limit=50):
        out.append({"key": f"handoff:{h['id']}", "kind": "handoff", "text": f"{h['from_name'] or h['from']} handed you something: {str(h['note'])[:140]}", "link": h["link"], "at": h["at"], "read": bool(h.get("read"))})
    if role in ("MANAGER", "ADMIN"):
        from app.services import my_day, today_cache

        got = today_cache.serve("my_day", user, lambda: my_day.items(user), {"items": []})
        for r in got.get("items", []):
            if r.get("kind") == "approval":
                out.append({"key": f"approval:{r['id']}", "kind": "approval", "text": r["sentence"][:200], "link": r.get("link") or "/today", "at": None})
    since = datetime.now(timezone.utc) - timedelta(days=7)
    with SessionLocal() as db:
        mine = {r.number: r for r in db.query(RfqDB).filter(RfqDB.owner_email.isnot(None), RfqDB.retired_at.is_(None)) if (r.owner_email or "").strip().lower() == email}
        if mine:
            for m in db.query(MailLogDB).filter(MailLogDB.direction == "in", MailLogDB.received_at >= since).order_by(MailLogDB.id.desc()).limit(300):
                num = next((n for n in mine if n in (m.subject or "")), None)
                if num:
                    at = m.received_at.replace(tzinfo=m.received_at.tzinfo or timezone.utc).isoformat() if m.received_at else None
                    out.append({"key": f"reply:{m.id}", "kind": "reply", "text": f"A reply arrived on {num}: {str(m.subject or '')[:100]}", "link": f"/orders?kind=rfq&ref={num}", "at": at})
    try:
        for f in follow.following(user)["items"]:
            if f.get("changed_since_seen"):
                out.append({"key": f"follow:{f['item_kind']}:{f['item_ref']}:{str(f.get('changed_at') or '')[:19]}", "kind": "followed_change", "text": f"{f['title']} changed since you looked", "link": f["link"],
                            "at": f.get("changed_at")})
    except Exception:  # noqa: BLE001 - one source never breaks the list
        pass
    return out


def listing(user: Dict[str, Any], unread_only: bool = False, limit: int = 100) -> Dict[str, Any]:
    items: Dict[str, Dict[str, Any]] = {}
    for c in _candidates(user):
        items.setdefault(c["key"], c)                                                    # one notification per key, however many sources saw it
    with SessionLocal() as db:
        st = _read_state(db, _me(user))
    def _ts(val: Any) -> float:
        if not val:
            return 0.0
        try:
            return datetime.fromisoformat(str(val)).timestamp()
        except (TypeError, ValueError):
            return 0.0

    rows = []
    for c in items.values():
        c["read"] = bool(c.get("read")) or c["key"] in st["keys"] or bool(st["before"] and c.get("at") and str(c["at"]) <= st["before"])
        rows.append(c)
    rows.sort(key=lambda r: (r["read"], -_ts(r.get("at"))))
    unread = sum(1 for r in rows if not r["read"])
    if unread_only:
        rows = [r for r in rows if not r["read"]]
    return {"unread": unread, "total": len(items), "items": rows[:max(1, min(int(limit), 300))]}


def mark_read(user: Dict[str, Any], keys: List[str]) -> Dict[str, Any]:
    keys = [str(k)[:200] for k in keys if k][:200]
    if not keys:
        raise ValueError("Say which notifications.")
    with SessionLocal() as db:
        db.add(AiSuggestionDB(feature=FEATURE, status="INFO", title="Read", reference=_me(user), provider="manual", needs_review=False, input={"keys": keys}, created_by=_me(user)))
        db.commit()
    return {"read": len(keys), "unread": listing(user)["unread"]}


def read_all(user: Dict[str, Any]) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    keys = [c["key"] for c in listing(user)["items"] if not c["read"]]
    with SessionLocal() as db:
        db.add(AiSuggestionDB(feature=FEATURE, status="INFO", title="Read all", reference=_me(user), provider="manual", needs_review=False, input={"all_before": now, "keys": keys[:300]}, created_by=_me(user)))
        db.commit()
    return {"read": len(keys), "unread": 0}
