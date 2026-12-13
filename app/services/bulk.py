"""Bulk actions on a list of Today rows: take, assign, snooze, close. Each row is checked and done on its own (role, version), one audit entry per row, one row's failure never stops the rest."""
import hashlib
from typing import Any, Dict, List

from app.core.audit import audit_log

ACTIONS = ("take", "assign", "snooze", "close")
MAX_ROWS = 50


def rfq_version(row: Dict[str, Any]) -> str:
    return hashlib.sha256("|".join(str(row.get(k) or "") for k in ("status", "owner_email", "quote_number")).encode()).hexdigest()[:10]


def _result(row: Dict[str, Any], ok: bool, message: str, **extra: Any) -> Dict[str, Any]:
    return {"kind": row.get("kind"), "ref": str(row.get("ref")), "ok": ok, "message": message, **extra}


def _rfq(action: str, row: Dict[str, Any], body: Dict[str, Any], user: Dict[str, Any], staff_emails: set | None = None) -> Dict[str, Any]:
    from app.services.coordination import rfqs

    lock = getattr(rfqs, "_write_lock", None)
    if lock is not None:
        lock.acquire()
    try:
        cur = rfqs.get(row["ref"])
        if row.get("version") and row["version"] != rfq_version(cur):
            return _result(row, False, "It changed since you loaded the list. Reload and try again.", changed=True, version=rfq_version(cur))
        me = (user.get("email") or "").strip()
        if action == "take":
            owner = (cur.get("owner_email") or "").strip()
            if owner and owner.casefold() != me.casefold():
                return _result(row, False, f"Already belongs to {owner}.")
            changes = {"owner_email": me}
        elif action == "assign":
            to = (body.get("to") or "").strip().lower()
            if staff_emails is None:
                from app.services.coordination import updates

                staff_emails = {p["email"] for p in updates.people()}
            if to not in staff_emails:
                return _result(row, False, "Choose someone at Allied to assign it to.")
            changes = {"owner_email": to}
        elif action == "close":
            if cur["status"] in rfqs.CLOSED:
                return _result(row, False, "Already closed.")
            changes = {"status": "NO_BID", "reason": str(body.get("reason") or "closed in bulk")[:200]}
        else:
            return _result(row, False, "A quote request cannot be snoozed here.")
        new = rfqs.update(cur["id"], changes, user)
        return _result(row, True, "Done.", version=rfq_version(new))
    finally:
        if lock is not None:
            lock.release()


def _alert(action: str, row: Dict[str, Any], body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.coordination import notify

    me = (user.get("email") or "").strip()
    boss = user.get("role") in ("MANAGER", "ADMIN")
    try:
        nid = int(row["ref"])
    except (TypeError, ValueError):
        return _result(row, False, "Not an alert id.")
    if action == "snooze":
        r = notify.snooze(nid, me, hours=body.get("hours") or 24, any_alert=boss)
    elif action == "close":
        r = notify.acknowledge(nid, me, any_alert=boss)
    elif action == "take":
        r = notify.assign(nid, me, me, any_alert=boss)
    else:
        r = notify.assign(nid, me, str(body.get("to") or ""), any_alert=boss)
    bad = {"missing": "Not found, or already gone.", "done": "Already handled.", "forbidden": "That one is not yours to change.", "bad": "That value is not allowed."}
    if isinstance(r, str) and r in bad:
        return _result(row, False, bad[r])
    return _result(row, True, "Done.")


def run(action: str, rows: List[Dict[str, Any]], body: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    if action not in ACTIONS:
        raise ValueError(f"The action must be one of: {', '.join(ACTIONS)}.")
    if not rows or len(rows) > MAX_ROWS:
        raise ValueError(f"Send between 1 and {MAX_ROWS} rows.")
    if user.get("role") not in ("OPERATOR", "MANAGER", "ADMIN"):
        raise PermissionError("Your role cannot change these.")
    staff_emails = None
    if action == "assign":
        from app.services.coordination import updates

        staff_emails = {p["email"] for p in updates.people()}
    results = []
    for row in rows:
        row = dict(row or {})
        try:
            kind = str(row.get("kind") or "")
            if kind == "rfq":
                res = _rfq(action, row, body, user, staff_emails=staff_emails)
            elif kind == "alert":
                res = _alert(action, row, body, user)
            else:
                res = _result(row, False, "That kind of row cannot be changed in bulk.")
        except (LookupError, ValueError) as exc:
            res = _result(row, False, str(exc) or "Could not do that.")
        except Exception as exc:  # noqa: BLE001 - one bad row must not stop the rest
            res = _result(row, False, "Something went wrong with this one.")
        audit_log(action=f"BULK_{action.upper()}", resource_type=str(row.get("kind") or "row").upper(), resource_id=str(row.get("ref"))[:60], actor_email=user.get("email", ""),
                  actor_role=user.get("role", ""), detail=("ok" if res["ok"] else "refused: " + res["message"])[:200])
        results.append(res)
    return {"action": action, "done": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"]), "results": results}
