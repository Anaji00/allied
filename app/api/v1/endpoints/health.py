"""Diagnostic health check endpoint verifying ODBC, COM SDK, and catalog caches."""

from datetime import datetime, timezone
from typing import Any, Dict
from fastapi import APIRouter, Depends, status

from app.config import settings
from app.core.container import get_entity_matcher
from app.core.security import require_manager, require_viewer
from app.services.sage_odbc import SageODBCReader
from app.services.sage_sdk_writer import SageSDKWriter

router = APIRouter()
matcher = get_entity_matcher()
odbc_reader = SageODBCReader(matcher)
sdk_writer = SageSDKWriter()


@router.get(
    "/live",
    status_code=status.HTTP_200_OK,
    summary="Unauthenticated liveness probe",
)
def liveness() -> Dict[str, Any]:
    """Says only that the process is answering, for uptime monitors and probes.

    Configuration, catalogue sizes and component state live behind auth on
    the diagnostic route below.
    """
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


@router.get(
    "",
    status_code=status.HTTP_200_OK,
    summary="System Diagnostic Heartbeat",
)
def system_health(_user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    """
    Returns live health state across all bridge components:
    - Actian Zen PSQL ODBC readiness
    - Sage 50 COM SDK write layer status
    - In-memory catalog record counts
    - Runtime configuration flags
    """
    from app.services import worker_health

    odbc_status = odbc_reader.test_connection()
    from app.core.database import connection_health

    workers = worker_health.snapshot()
    database = connection_health()
    from app.core.database import check_live_database

    file_check = check_live_database()
    from app.core.database import schema_state

    return {
        "service": settings.APP_NAME,
        "status": "database_newer_than_app" if schema_state.get("mode") == "newer" else "damaged" if not file_check["ok"] else "degraded" if (workers["red"] or database["failed_opens_last_hour"]) else "healthy",
        "workers": workers,
        "database": {**database, "file_check": file_check},
        "schema": {**schema_state},
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "environment": settings.APP_ENV,
        "environment_label": "Live" if settings.is_production else "Test",
        "simulation_mode": not settings.sage_live,
        "components": {
            "sage_odbc_reader": {**odbc_status, "source_label": "Sage 50"},          # the screen shows this, not the raw DSN name ("Peachtree")
            "sage_com_sdk_writer": {
                "status": "ready",
                "mode": "live_com" if settings.sage_live else "simulation",
                "transactions_executed": len(sdk_writer.transaction_log),
            },
            "in_memory_catalogs": {
                "items_loaded": len(matcher.items_cache),
                "customers_loaded": len(matcher.customers_cache),
                "vendors_loaded": len(matcher.vendors_cache),
                "aliases_loaded": len(matcher.alias_dict),
            },
            "compliance_rules": {
                "min_gross_margin_pct": settings.MIN_GROSS_MARGIN_PCT,
                "blind_shipping_default": settings.DEFAULT_BLIND_SHIPPING,
            },
        },
    }


@router.get("/setup", summary="The few settings that must be right, what stops working while each is blank, and how to fix it")
def setup(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import setup_check

    return setup_check.checklist()


@router.get("/replica", summary="The optional live copy of the database: how old it is, and whether that is within the limit")
def replica_status(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import replica

    return replica.status()


@router.get("/backups", summary="The database backups: when the last was made, whether it passed its restore check, and the list")
def backups_status(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import backups

    return backups.status()


@router.post("/backups/run", summary="Make a backup now (and check it can be restored)")
def backups_run(_user: dict = Depends(require_manager)) -> Dict[str, Any]:
    from app.services import backups

    return backups.run()
