"""The defect, remake and credit log, as fields instead of notes: what happened, on which job and vendor, what it cost (managers only, USD) and how it ended."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.core.money import parse_amount
from app.models.db_models import JobDB, QualityEventDB

KINDS = ("DEFECT", "REMAKE", "CREDIT")


class QualityError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _manager(user: Dict[str, Any]) -> bool:
    return str(user.get("role") or "").upper() in ("MANAGER", "ADMIN")


def _view(e: QualityEventDB, user: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": e.id, "kind": e.kind, "job_id": e.job_id, "order_ref": e.order_ref, "vendor": e.vendor, "customer": e.customer, "description": e.description,
            "amount": (f"{Decimal(str(e.amount)):.2f}" if (e.amount is not None and _manager(user)) else None), "status": e.status, "outcome": e.outcome, "created_by": e.created_by,
            "created_at": e.created_at.isoformat() if e.created_at else None, "closed_by": e.closed_by, "closed_at": e.closed_at.isoformat() if e.closed_at else None}


def add(data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(data.get("kind") or "").strip().upper()
    if kind not in KINDS:
        raise QualityError(422, "Say what it is: defect, remake or credit.")
    desc = " ".join(str(data.get("description") or "").split())
    if len(desc) < 8:
        raise QualityError(422, "Describe what happened (at least a short sentence).")
    amount: Optional[Decimal] = None
    if data.get("amount") not in (None, ""):
        if not _manager(user):
            raise QualityError(403, "Only a manager records the amount of a remake or credit.")
        try:
            amount = parse_amount(data["amount"], "amount")
        except ValueError as exc:
            raise QualityError(422, str(exc))
    job_id = None
    if data.get("job"):
        with SessionLocal() as db:
            j = db.query(JobDB).filter(JobDB.ref == str(data["job"]).strip()).first()
            if j is None:
                raise QualityError(404, f"There is no job '{str(data['job'])[:30]}'.")
            job_id = j.id
    with SessionLocal() as db:
        e = QualityEventDB(kind=kind, job_id=job_id, order_ref=str(data.get("order_ref") or "")[:64] or None, vendor=str(data.get("vendor") or "")[:256] or None, customer=str(data.get("customer") or "")[:256] or None,
                           description=desc[:1000], amount=amount, status="OPEN", created_by=user.get("email"))
        db.add(e)
        db.commit()
        db.refresh(e)
        out = _view(e, user)
    audit_log(action="QUALITY_EVENT_LOGGED", resource_type="QUALITY_EVENT", resource_id=str(out["id"]), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{kind}: {desc[:100]}")
    return out


def close(event_id: int, outcome: Any, user: Dict[str, Any]) -> Dict[str, Any]:
    text = " ".join(str(outcome or "").split())
    if len(text) < 4:
        raise QualityError(422, "Say how it ended (a few words).")
    with SessionLocal() as db:
        e = db.get(QualityEventDB, int(event_id))
        if e is None:
            raise QualityError(404, "There is no such entry.")
        if e.status == "CLOSED":
            raise QualityError(409, "That entry is already closed.")
        e.status, e.outcome, e.closed_by, e.closed_at = "CLOSED", text[:500], user.get("email"), datetime.now(timezone.utc)
        db.commit()
        out = _view(e, user)
    audit_log(action="QUALITY_EVENT_CLOSED", resource_type="QUALITY_EVENT", resource_id=str(event_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=text[:100])
    return out


def listing(user: Dict[str, Any], status: str = "", kind: str = "", vendor: str = "") -> Dict[str, Any]:
    with SessionLocal() as db:
        q = db.query(QualityEventDB).order_by(QualityEventDB.id.desc())
        if status.upper() in ("OPEN", "CLOSED"):
            q = q.filter(QualityEventDB.status == status.upper())
        if kind.upper() in KINDS:
            q = q.filter(QualityEventDB.kind == kind.upper())
        if vendor.strip():
            q = q.filter(QualityEventDB.vendor.ilike(f"%{vendor.strip()[:60]}%"))
        rows: List[QualityEventDB] = q.limit(300).all()
        items = [_view(e, user) for e in rows]
    return {"total": len(items), "items": items, "open": sum(1 for i in items if i["status"] == "OPEN")}
