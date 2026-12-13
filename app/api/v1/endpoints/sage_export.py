"""FastAPI router for Sage 50 US standard import CSV batch exports."""

from typing import Annotated, Any, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.view_models import SageOverview
from app.core.audit import audit_log
from app.core.security import require_manager, require_operator
from app.services import sage_batches

from app.services.sage_export_service import (
    SageExportSummary,
    sage_export_service,
)

router = APIRouter()

# Lists the orders a download marked as exported, so the screen can offer to
# undo it if the file never saved.
EXPORTED_HEADER = "X-Sage-Exported-Orders"
BATCH_HEADER = "X-Batch-Id"            # the batch row this download created (when it marked orders)


def _csv(content: str, filename: str, marked: List[str], batch_id: Optional[int] = None) -> Response:
    headers = {"Content-Disposition": f"attachment; filename={filename}"}
    if marked:
        headers[EXPORTED_HEADER] = ",".join(marked)
    if batch_id:
        headers[BATCH_HEADER] = str(batch_id)
    return Response(content=content, media_type="text/csv", headers=headers)


@router.get(
    "/summary",
    response_model=SageExportSummary,
    summary="Get Sage 50 Export Batch Summary Metrics",
)
def get_sage_export_summary(only_new: bool = True, _user: dict = Depends(require_manager)) -> SageExportSummary:
    """Returns total volume, sales order counts, and purchase order counts ready for export: by default only the orders not yet marked as sent (the same ones the Orders list shows as not sent to Sage)."""
    return sage_export_service.get_batch_summary(only_new=only_new)


@router.get("/overview", summary="The export page in one call, in plain words: what is ready, the last file, the history, and what can be put back", response_model=SageOverview, response_model_exclude_unset=True)
def get_sage_export_overview(limit: int = 10, _user: dict = Depends(require_manager)):
    from app.services.sage_export_service import overview

    return overview(limit)


@router.get(
    "/sales-orders",
    summary="Download Sage 50 Sales Orders CSV (SO_IMPORT.CSV)",
)
def download_sales_orders_csv(
    customer: Optional[str] = None,
    only_new: bool = False,
    mark_exported: bool = False,
    _user: dict = Depends(require_manager),
):
    """Generates and returns standard SO_IMPORT.CSV formatted for Sage 50 US.

    only_new=true&mark_exported=true is the daily routine: each order reaches
    Sage once, so a re-run never imports a duplicate sales order.

    Orders are marked exported when the file is generated, not when the
    download completes. The marked sales order numbers come back in the
    X-Sage-Exported-Orders header; if the file never saved, POST them to
    /sage/export/unmark. Marking is atomic -- each order is claimed with a
    conditional update and the file holds exactly the claimed orders, so two
    overlapping requests never both export the same order.
    """
    csv_data, marked = sage_export_service.export_sales_orders(
        customer_filter=customer, only_new=only_new, mark_exported=mark_exported, actor=_user.get("email", "")
    )
    return _csv(csv_data, "SO_IMPORT.CSV", marked, sage_export_service.last_batch_id)


@router.get(
    "/purchase-orders",
    summary="Download Sage 50 Purchase Orders CSV (PO_IMPORT.CSV)",
)
def download_purchase_orders_csv(
    vendor: Optional[str] = None,
    only_new: bool = False,
    mark_exported: bool = False,
    _user: dict = Depends(require_manager),
):
    """Generates and returns standard PO_IMPORT.CSV formatted for Sage 50 US.

    only_new / mark_exported work as for sales orders, with a separate mark,
    so each order's vendor POs reach Sage once. A vendor filter never marks.
    """
    csv_data, marked = sage_export_service.export_purchase_orders(
        vendor_filter=vendor, only_new=only_new, mark_exported=mark_exported, actor=_user.get("email", "")
    )
    return _csv(csv_data, "PO_IMPORT.CSV", marked, sage_export_service.last_batch_id)


class UnmarkBody(BaseModel):
    kind: Optional[Literal["sales-orders", "purchase-orders"]] = None
    sales_order_numbers: Optional[List[str]] = Field(default=None, max_length=5000)
    batch_id: Optional[int] = Field(default=None, ge=1, le=10**9)       # put back a whole batch (same as POST /batches/{id}/put-back)
    reason: str = Field(default="", max_length=500)


class UnmarkOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    reset: List[str] = []
    batch_id: Optional[int] = None


class BatchOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    kind: Literal["sales_orders", "purchase_orders"]
    created_by: Optional[str] = None
    created_at: Optional[str] = None
    file_name: str
    file_sha256: str
    order_ids: List[str] = []
    order_count: int = 0
    status: Literal["downloaded", "imported", "put_back"]
    imported_by: Optional[str] = None
    imported_at: Optional[str] = None
    put_back_by: Optional[str] = None
    put_back_at: Optional[str] = None
    put_back_reason: Optional[str] = None
    orders_reset: Optional[List[str]] = None


class PutBackBody(BaseModel):
    reason: str = Field(default="", max_length=500)


def _batch_errors(fn, *a):
    try:
        return fn(*a)
    except sage_batches.BatchNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except sage_batches.BatchConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except sage_batches.ReasonNeeded as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/batches", summary="The history of export files: what was in each, who took it, and whether it was imported or put back", response_model=List[BatchOut])
def list_batches(limit: int = 50, kind: str = "", _user: dict = Depends(require_operator)):
    return sage_batches.listing(limit, kind)


@router.post("/batches/{batch_id}/imported", summary="Say this file was imported into Sage (it can no longer be changed)", response_model=BatchOut)
def batch_imported(batch_id: Annotated[int, Path(ge=1, le=10**9)], user: dict = Depends(require_operator)):
    return _batch_errors(sage_batches.mark_imported, batch_id, user.get("email", ""))


@router.post("/batches/{batch_id}/put-back", summary="Put this whole file back so its orders go in the next one (a reason is needed once it was imported)", response_model=BatchOut)
def batch_put_back(batch_id: Annotated[int, Path(ge=1, le=10**9)], body: PutBackBody, user: dict = Depends(require_manager)):
    return _batch_errors(sage_batches.put_back, batch_id, user.get("email", ""), body.reason)


@router.post("/unmark", summary="Put orders (or a whole batch) back in the next export (the file never arrived)", response_model=UnmarkOut)
def unmark_exported(body: UnmarkBody, user: dict = Depends(require_manager)):
    if body.batch_id:
        out = _batch_errors(sage_batches.put_back, body.batch_id, user.get("email", ""), body.reason)
        return {"reset": out.get("orders_reset", []), "batch_id": body.batch_id}
    if not body.kind or not body.sales_order_numbers:
        raise HTTPException(status_code=422, detail="Send either a batch_id, or a kind and the sales_order_numbers to put back.")
    k = "so" if body.kind == "sales-orders" else "po"
    held = sage_batches.imported_holding(k, body.sales_order_numbers)
    if held and len((body.reason or "").strip()) < sage_batches.MIN_REASON:
        raise HTTPException(status_code=400, detail=f"These orders are in a file already marked imported (batch {held[0]}): say why they are being put back (at least a few words), because Sage may already hold them.")
    reset = sage_export_service.unmark_exported(
        body.sales_order_numbers, kind=k,
        actor=user.get("email", ""),
    )
    if held:
        audit_log(action="SAGE_50_UNMARK_IMPORTED", resource_type="SAGE_BATCH", resource_id=str(held[0]), actor_email=user.get("email", ""), actor_role=user.get("role", ""),
                  detail=f"{len(reset)} order(s) of imported batch(es) {', '.join(str(h) for h in held[:5])} put back by number. Reason: {body.reason.strip()[:300]}")
    return {"reset": reset}


@router.post(
    "/batch",
    summary="Generate Full In-Memory Batch Bundle Payload",
)
def generate_batch_bundle(_user: dict = Depends(require_manager)):
    """Returns JSON containing both SO_IMPORT.CSV and PO_IMPORT.CSV contents and metrics."""
    summary = sage_export_service.get_batch_summary()
    so_csv = sage_export_service.generate_sales_orders_csv()
    po_csv = sage_export_service.generate_purchase_orders_csv()
    return {
        "summary": summary.model_dump(),
        "files": {
            "SO_IMPORT.CSV": so_csv,
            "PO_IMPORT.CSV": po_csv,
        },
    }
