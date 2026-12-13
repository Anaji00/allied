"""Hand-offs: "this one is yours now, here is the note." Stored in the existing ai_suggestions table (feature "handoff"); nothing is sent outside the app; every one is audited."""
from datetime import datetime, timezone
from typing import Any, Dict, List

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import AiSuggestionDB

FEATURE = "handoff"
ITEM_KINDS = ("rfq", "job", "po", "company", "other")


class HandoffError(ValueError):
    pass


def _me(user: Dict[str, Any]) -> str:
    return (user.get("email") or "").strip().lower()


def create(to: str, note: str, user: Dict[str, Any], item_kind: str = "", item_ref: str = "") -> Dict[str, Any]:
    from app.services.coordination import updates

    to = (to or "").strip().lower()
    note = " ".join(str(note or "").split())
    if not note or len(note) > 1000:
        raise HandoffError("Write a short note (up to 1000 characters) so they know what to do.")
    person = next((p for p in updates.people() if p["email"] == to), None)
    if person is None:
        raise HandoffError("That is not someone at Allied. Choose a person from the list.")
    if to == _me(user):
        raise HandoffError("A hand-off goes to someone else.")
    item_kind = (item_kind or "other").strip().lower()
    if item_kind not in ITEM_KINDS:
        raise HandoffError(f"The kind must be one of: {', '.join(ITEM_KINDS)}.")
    at = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = AiSuggestionDB(feature=FEATURE, status="SUGGESTED", title=f"Hand-off to {person['name']}", reference=to, provider="manual", needs_review=False,
                             input={"from": _me(user), "from_name": user.get("full_name") or user.get("name") or _me(user), "to": to, "note": note, "item_kind": item_kind, "item_ref": str(item_ref or "")[:120], "at": at.isoformat()},
                             created_at=at, created_by=_me(user))
        db.add(row)
        db.commit()
        hid = row.id
    audit_log(action="HANDOFF_CREATED", resource_type="HANDOFF", resource_id=str(hid), actor_email=_me(user), actor_role=user.get("role", ""), detail=f"to {to}; {item_kind} {item_ref}"[:200])
    return {"id": hid, "to": to, "to_name": person["name"], "note": note, "item_kind": item_kind, "item_ref": str(item_ref or ""), "message": f"Handed to {person['name']}. They will see it on their Today brief."}


def _view(r: AiSuggestionDB) -> Dict[str, Any]:
    d = r.input or {}
    return {"id": r.id, "from": d.get("from"), "from_name": d.get("from_name"), "note": d.get("note"), "item_kind": d.get("item_kind"), "item_ref": d.get("item_ref"), "at": d.get("at"),
            "read": r.status != "SUGGESTED", "link": _link(d.get("item_kind"), d.get("item_ref"))}


def _link(kind: Any, ref: Any) -> str:
    from urllib.parse import quote

    ref = str(ref or "").strip()
    if not ref:
        return "/"
    q = quote(ref, safe="")
    return {"rfq": f"/orders?kind=rfq&ref={q}", "job": f"/jobs/{q}", "po": __import__("app.services.coordination.purchase_orders", fromlist=["x"]).po_bare_link(ref), "company": f"/contacts/{q}"}.get(str(kind), "/")


def for_me(user: Dict[str, Any], unread_only: bool = True, limit: int = 50) -> List[Dict[str, Any]]:
    with SessionLocal() as db:
        q = db.query(AiSuggestionDB).filter(AiSuggestionDB.feature == FEATURE, AiSuggestionDB.reference == _me(user))
        if unread_only:
            q = q.filter(AiSuggestionDB.status == "SUGGESTED")
        return [_view(r) for r in q.order_by(AiSuggestionDB.id.desc()).limit(limit)]


def mark_read(hid: int, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        r = db.get(AiSuggestionDB, hid)
        if r is None or r.feature != FEATURE or r.reference != _me(user):
            raise LookupError("That hand-off is not yours.")
        r.status = "INFO"
        db.commit()
    return {"id": hid, "read": True}
