"""The history of Sage export files: each download is one batch (the orders in it, who took it, the file's SHA-256), then someone says it was imported,
or puts it back so its orders go out in the next file. A batch is never deleted, never changed once imported, and never listed twice.

Reads and the app's own tables only: nothing here talks to Sage or to monday. The orders' own "sent to Sage" marks are the only other thing changed (put-back)."""
from datetime import datetime, timezone
from typing import Any, Dict, List

from app.core.audit import audit_log
from app.core.database import SessionLocal
from app.models.db_models import OrderDB, SageExportBatchDB

KINDS = ("sales_orders", "purchase_orders")
MIN_REASON = 4


class BatchNotFound(Exception):
    pass


class BatchConflict(Exception):
    """The batch is not in a state that allows this (already imported, already put back)."""


class ReasonNeeded(Exception):
    pass


def _iso(v) -> Any:
    return v.isoformat() if v else None


def as_dict(b: SageExportBatchDB) -> Dict[str, Any]:
    ids = list(b.order_ids or [])
    return {"id": b.id, "kind": b.kind, "created_by": b.created_by, "created_at": _iso(b.created_at), "file_name": b.file_name, "file_sha256": b.file_sha256,
            "order_ids": ids, "order_count": len(ids), "status": b.status, "imported_by": b.imported_by, "imported_at": _iso(b.imported_at),
            "put_back_by": b.put_back_by, "put_back_at": _iso(b.put_back_at), "put_back_reason": b.put_back_reason}


def listing(limit: int = 50, kind: str = "") -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit or 50), 500))
    with SessionLocal() as db:
        q = db.query(SageExportBatchDB)
        if kind in KINDS:
            q = q.filter(SageExportBatchDB.kind == kind)
        return [as_dict(b) for b in q.order_by(SageExportBatchDB.id.desc()).limit(limit).all()]


def get(batch_id: int) -> Dict[str, Any]:
    with SessionLocal() as db:
        b = db.get(SageExportBatchDB, int(batch_id))
        if not b:
            raise BatchNotFound("There is no such export batch.")
        return as_dict(b)


def mark_imported(batch_id: int, who: str) -> Dict[str, Any]:
    """Someone confirms the file was imported into Sage. Only a freshly downloaded batch can be marked; an imported one never changes again."""
    with SessionLocal() as db:
        b0 = db.get(SageExportBatchDB, int(batch_id))
        if b0 is not None and b0.status == "downloaded":
            column = OrderDB.sage_exported_at if b0.kind == "sales_orders" else OrderDB.sage_po_exported_at
            ids0 = list(dict.fromkeys(b0.order_ids or []))
            if ids0 and db.query(OrderDB).filter(OrderDB.sales_order_number.in_(ids0), column.is_(None)).count():
                raise BatchConflict("Some orders in this file were put back by hand after it was made, so the next file will carry them again. Put the whole batch back instead of marking it imported.")
        n = (db.query(SageExportBatchDB).filter(SageExportBatchDB.id == int(batch_id), SageExportBatchDB.status == "downloaded")
             .update({"status": "imported", "imported_by": (who or "")[:320], "imported_at": datetime.now(timezone.utc)}, synchronize_session=False))
        db.commit()
        b = db.get(SageExportBatchDB, int(batch_id))
        if not b:
            raise BatchNotFound("There is no such export batch.")
        if not n:
            raise BatchConflict("This batch is already " + ("imported" if b.status == "imported" else "put back") + ", so it cannot be marked imported.")
        out = as_dict(b)
    audit_log(action="SAGE_50_BATCH_IMPORTED", resource_type="SAGE_BATCH", resource_id=str(batch_id), actor_email=who or "system", detail=f"Batch {batch_id} ({out['kind']}, {out['order_count']} order(s)) marked imported.")
    return out


def put_back(batch_id: int, who: str, reason: str = "") -> Dict[str, Any]:
    """Resets exactly this batch's orders so the next file carries them again. An imported batch needs a reason (it may already be in Sage); a batch put back once is never put back twice.
    An order that a LATER, still-standing batch has taken is left alone: putting back an old file must not undo a newer one."""
    reason = (reason or "").strip()
    with SessionLocal() as db:
        b = db.get(SageExportBatchDB, int(batch_id))
        if not b:
            raise BatchNotFound("There is no such export batch.")
        if b.status == "put_back":
            raise BatchConflict("This batch was already put back.")
        if b.status == "imported" and len(reason) < MIN_REASON:
            raise ReasonNeeded("This batch is marked imported: say why it is being put back (at least a few words), because Sage may already hold these orders.")
        was = b.status
        won = db.query(SageExportBatchDB).filter(SageExportBatchDB.id == b.id, SageExportBatchDB.status == was).update({"status": "put_back"}, synchronize_session=False)      # one conditional step: of two simultaneous put-backs only one wins
        if not won:
            db.rollback()
            now_b = db.get(SageExportBatchDB, int(batch_id))
            if now_b and now_b.status == "imported":
                raise BatchConflict("This batch was just marked imported. Reload and give a reason to put it back.")
            raise BatchConflict("This batch was already put back.")
        column = OrderDB.sage_exported_at if b.kind == "sales_orders" else OrderDB.sage_po_exported_at
        later = (db.query(SageExportBatchDB).filter(SageExportBatchDB.kind == b.kind, SageExportBatchDB.id > b.id, SageExportBatchDB.status != "put_back").all())
        taken_later = {n for lb in later for n in (lb.order_ids or [])}
        ids = [n for n in dict.fromkeys(b.order_ids or []) if n not in taken_later]
        reset: List[str] = []
        for n in ids:
            if db.query(OrderDB).filter(OrderDB.sales_order_number == n, column.isnot(None)).update({column: None}, synchronize_session=False):
                reset.append(n)
        b.status, b.put_back_by, b.put_back_at, b.put_back_reason = "put_back", (who or "")[:320], datetime.now(timezone.utc), reason[:500] or None
        db.commit()
        out = as_dict(b)
    out["orders_reset"] = reset
    audit_log(action="SAGE_50_BATCH_PUT_BACK", resource_type="SAGE_BATCH", resource_id=str(batch_id), actor_email=who or "system",
              detail=f"Batch {batch_id} ({out['kind']}, was {was}) put back; {len(reset)} order(s) will go in the next file: {', '.join(reset[:20])}. Reason: {reason or 'none given'}")
    return out


def imported_holding(kind: str, numbers: List[str]) -> List[int]:
    """Ids of imported (not put back) batches of this kind ("so"/"sales_orders" or "po"/"purchase_orders") that hold any of these sales order numbers."""
    want = set(numbers or [])
    k_map = {"so": "sales_orders", "sales_orders": "sales_orders", "po": "purchase_orders", "purchase_orders": "purchase_orders"}
    if kind not in k_map:
        raise ValueError(f"Unknown batch kind: {kind}")
    k = k_map[kind]
    with SessionLocal() as db:
        return [b.id for b in db.query(SageExportBatchDB).filter(SageExportBatchDB.kind == k, SageExportBatchDB.status == "imported").all() if want & set(b.order_ids or [])]
