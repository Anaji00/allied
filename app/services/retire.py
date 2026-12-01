"""Retire test and demo records: a manager marks an order, a request for a quote or a job as retired. It disappears from the lists and from the Sage export, nothing is deleted, and it can be put back.
Every retire and every undo is audited with who and why. Nobody edits the database: this is the way the owner cleans up test data from inside the app."""
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import JobDB, OrderDB, RfqDB

KINDS = ("order", "rfq", "job")
_TESTY = re.compile(r"(?i)(?<![a-z])(test|testing|demo|sample|dummy|do[\s_-]?not[\s_-]?use|asdf)(?![a-z])")


class RetireError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _find(db, kind: str, ref: str):
    ref = str(ref or "").strip()
    if kind not in KINDS:
        raise RetireError(422, "Say what to retire: order, rfq or job.")
    if not ref:
        raise RetireError(422, "Say which one (its number).")
    if kind == "order":
        row = db.query(OrderDB).filter((OrderDB.sales_order_number == ref) | (OrderDB.sales_order_number == f"SO-{ref}") | (OrderDB.order_id == ref)).first()
    elif kind == "rfq":
        row = db.query(RfqDB).filter(RfqDB.number == ref).first()
    else:
        row = db.query(JobDB).filter(JobDB.ref == ref).first()
    if row is None:
        raise RetireError(404, f"There is no {kind} '{ref[:40]}'.")
    return row


def _label(kind: str, row: Any) -> Dict[str, Any]:
    if kind == "order":
        return {"kind": kind, "ref": row.sales_order_number, "what": f"{row.customer_name}, customer PO {row.customer_po_number}"}
    if kind == "rfq":
        return {"kind": kind, "ref": row.number, "what": f"{row.customer}: {row.subject}"}
    return {"kind": kind, "ref": row.ref, "what": f"{row.customer or ''}: {row.title}"}


def retire(kind: str, ref: str, reason: str, user: Dict[str, Any]) -> Dict[str, Any]:
    why = " ".join(str(reason or "").split())
    if len(why) < 8:
        raise RetireError(422, "Write the reason (at least a short sentence), for example \"test order made while trying the system\".")
    with SessionLocal() as db:
        row = _find(db, kind, ref)
        if row.retired_at is not None:
            raise RetireError(409, "That record is already retired.")
        row.retired_at, row.retired_by, row.retired_reason = _now(), user.get("email"), why[:256]
        db.commit()
        out = _label(kind, row)
    audit_log(action="RECORD_RETIRED", resource_type=kind.upper(), resource_id=out["ref"], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=why[:200])
    return {**out, "retired": True, "reason": why[:256]}


def undo(kind: str, ref: str, user: Dict[str, Any]) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = _find(db, kind, ref)
        if row.retired_at is None:
            raise RetireError(409, "That record is not retired.")
        row.retired_at = row.retired_by = row.retired_reason = None
        db.commit()
        out = _label(kind, row)
    audit_log(action="RECORD_UNRETIRED", resource_type=kind.upper(), resource_id=out["ref"], actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail="put back")
    return {**out, "retired": False}


def retired_list() -> Dict[str, Any]:
    out: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        for kind, model in (("order", OrderDB), ("rfq", RfqDB), ("job", JobDB)):
            for r in db.query(model).filter(model.retired_at.isnot(None)).order_by(model.retired_at.desc()).limit(200).all():
                out.append({**_label(kind, r), "retired_at": r.retired_at.isoformat(), "retired_by": r.retired_by, "reason": r.retired_reason})
    return {"items": out, "total": len(out)}


def candidates() -> Dict[str, Any]:
    """Records that look like tests or demos (the word test, demo, sample or dummy in a number, name or subject). A person decides each one; nothing is retired here."""
    out: List[Dict[str, Any]] = []
    with SessionLocal() as db:
        for r in db.query(OrderDB).filter(OrderDB.retired_at.is_(None)).limit(3000):
            hit = next((m.group(1) for t in (r.sales_order_number, r.customer_po_number, r.customer_name) for m in [_TESTY.search(str(t or ""))] if m), None)
            if hit:
                out.append({**_label("order", r), "why": f"says '{hit}'"})
        for r in db.query(RfqDB).filter(RfqDB.retired_at.is_(None)).limit(3000):
            hit = next((m.group(1) for t in (r.customer, r.subject) for m in [_TESTY.search(str(t or ""))] if m), None)
            if hit:
                out.append({**_label("rfq", r), "why": f"says '{hit}'"})
        for r in db.query(JobDB).filter(JobDB.retired_at.is_(None)).limit(3000):
            hit = next((m.group(1) for t in (r.title, r.customer) for m in [_TESTY.search(str(t or ""))] if m), None)
            if hit:
                out.append({**_label("job", r), "why": f"says '{hit}'"})
    return {"items": out, "total": len(out), "note": "These only look like tests. Check each one, then retire it with a reason. A retired record can be put back."}
