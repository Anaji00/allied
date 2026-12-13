"""FastAPI main application entrypoint, lifespan, CORS, and route mounting."""

import logging
import uuid
from contextlib import asynccontextmanager
from typing import AsyncGenerator
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import api_v1_router
from app.config import settings
from app.core.exceptions import (
    BridgeBaseException,
    ComplianceViolationError,
    EntityNotFoundError,
    )
from app.core.correlation import reset_correlation_id, set_correlation_id
from app.core.logging import logger
from app.services.entity_matcher import EntityMatcher


class _HideLinkSecrets(logging.Filter):
    """Phone approval links carry their signature in the address; the access log keeps only
    the path, so nobody reading the logs can reuse a link to send a draft."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "/assistant/quick/" in args[2]:
            record.args = args[:2] + (args[2].split("?", 1)[0],) + args[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_HideLinkSecrets())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan context manager to initialize database, seed admin, and pre-warm caches."""
    logger.info("Initializing Allied Universal Bridge microservice...")

    # Fail before anything listens: default secrets make every token forgeable.
    settings.assert_production_secrets()
    if not settings.is_production and settings.insecure_secrets():
        logger.warning("These secrets are empty or still the shipped defaults: %s. Set them in .env before anyone outside this machine can reach the app.", ", ".join(settings.insecure_secrets()))

    # Initialize persistent database (SQLite WAL)
    from app.core.database import init_database
    init_database()
    from app.services import account_safety

    account_safety.load_policy()
    logger.info("Database initialized (SQLite WAL mode)")
    from app.core.database import check_live_database

    sound = check_live_database(force=True)
    if not sound["ok"]:
        logger.critical("DATABASE DAMAGED at start-up: %s", " | ".join(sound["problems"][:5]))
        try:
            from app.services.coordination import notify

            notify.notify("database_damaged", f"db-damaged:{sound['checked_at'][:10]}", "The database file is damaged", sound["text"], severity="critical", include_leadership=True)
        except Exception:  # noqa: BLE001 - the log line above and the health page still say it
            pass

    # Seed admin account
    from app.core.security import seed_admin_user
    seed_admin_user()

    # Pre-warm entity matcher caches
    matcher = EntityMatcher()
    logger.info(
        f"Pre-warmed caches: {len(matcher.items_cache)} items, "
        f"{len(matcher.customers_cache)} customers, "
        f"{len(matcher.vendors_cache)} vendors, "
        f"{len(matcher.alias_dict)} aliases."
    )

    # Start watching the order mailbox. No-ops unless a mailbox is configured
    # and polling is switched on, so a default install is unchanged.
    from app.services.mailbox_poller import mailbox_poller
    mailbox_poller.start()

    from app.services.outbound_email_service import outbound_email_service
    logger.info(f"Outbound mail: {outbound_email_service.status()['detail']}")

    # The last good copy of the monday boards, so the screens are not blank while monday is slow or right after a restart.
    from app.services.coordination import boards as _boards
    logger.info(f"Boards: {_boards.load_saved()} board(s) put back from the saved copy.")

    # Drains monday webhook retries and anything a restart interrupted.
    from app.services.monday_events import monday_inbox_worker
    monday_inbox_worker.start()

    # Reads the projects board, checks schedules, sends alerts and the
    # weekday summary. Every automation runs here; monday only holds data.
    from app.services.coordination.schedule import coordination_worker
    coordination_worker.start()

    yield

    coordination_worker.stop()
    monday_inbox_worker.stop()
    mailbox_poller.stop()
    logger.info("Shutting down Allied Universal Bridge microservice...")


app = FastAPI(
    title="Allied Welding Systems Universal Engine",
    description="High-performance bridge connecting Monday.com with on-premise Sage 50 US Accounting.",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.api_docs_on else None,
    redoc_url="/redoc" if settings.api_docs_on else None,
    openapi_url="/openapi.json" if settings.api_docs_on else None,
)

# CORS Configuration
# A wildcard origin combined with allow_credentials is rejected by browsers and
# would expose the API to any site once real tokens are in play, so the allowed
# origins are explicit and configurable.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Correlation-ID"],
    expose_headers=["X-Correlation-ID", "X-Batch-Id", "X-Sage-Exported-Orders", "Content-Disposition"],
)


# Body size limit: refuse an oversized request on its Content-Length, before any form
# parsing or login check reads it to disk.
@app.middleware("http")
async def body_size_limit(request: Request, call_next):
    limit = settings.MAX_REQUEST_MB * 1024 * 1024
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        return JSONResponse(status_code=413, content={"detail": f"Request is larger than {settings.MAX_REQUEST_MB} MB."})
    return await call_next(request)


# A database newer than this app (migrated by a newer version): refuse normal requests with a plain message, answer /health so the cause is visible, and never write.
@app.middleware("http")
async def database_newer_than_app_middleware(request: Request, call_next):
    from app.core.database import schema_state

    if schema_state.get("mode") == "newer" and not request.url.path.rstrip("/").startswith("/api/v1/health") and request.url.path not in ("/", "/docs", "/openapi.json"):
        return JSONResponse(status_code=503, content={"detail": schema_state["message"], "mode": "database_newer_than_app"})
    return await call_next(request)


# Correlation ID Middleware — injects X-Correlation-ID into every request/response
@app.middleware("http")
async def monday_interactive_middleware(request: Request, call_next):
    """A person's request never sleeps through monday's retries: one try, then the saved copy."""
    from app.services import monday_throttle

    with monday_throttle.interactive():
        return await call_next(request)


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID") or uuid.uuid4().hex[:12]
    request.state.correlation_id = correlation_id
    # Published to a contextvar as well, so audit writes deep in the service
    # layer can pick it up without every function signature carrying it. The
    # audit_log table has had a correlation_id column all along that nothing
    # ever populated.
    token = set_correlation_id(correlation_id)
    try:
        response = await call_next(request)
    finally:
        reset_correlation_id(token)
    response.headers["X-Correlation-ID"] = correlation_id
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and response.status_code < 400 and request.url.path.startswith("/api/"):
        from app.services import today_cache

        today_cache.mark_dirty()                               # a write (approve, take, send, add...) changes what Today shows: the last good answer is kept, the next call rebuilds it and waits a few seconds for it
    return response


# Global Exception Handlers
from starlette.exceptions import HTTPException as _StarletteHTTPException  # noqa: E402

_AUTH_CODES = {"must_change_password": "password_change_required"}


@app.exception_handler(_StarletteHTTPException)
async def http_error_handler(request: Request, exc: _StarletteHTTPException) -> JSONResponse:
    """The usual {"detail": ...} answer, plus a machine-readable `code` (and `message`) when the refusal names a reason the screen can act on: password_change_required, sessions_ended, token_expired and so on."""
    headers = dict(getattr(exc, "headers", None) or {})
    body = {"detail": exc.detail}
    code = headers.get("X-Auth-Code")
    if code:
        body["code"] = _AUTH_CODES.get(code, code)
        body["message"] = exc.detail if isinstance(exc.detail, str) else "Not allowed."
    return JSONResponse(status_code=exc.status_code, content=body, headers=headers or None)


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Any error nobody planned for: the full traceback goes to the log with the request's method, path and an id, and the caller gets that id in a short plain answer (never the raw error)."""
    import uuid

    error_id = uuid.uuid4().hex[:10]
    logger.exception(f"Unexpected error {error_id} on {request.method} {request.url.path}: {type(exc).__name__}: {exc}")
    return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={"detail": "Something went wrong on our side. Try again; if it happens again, quote this number: " + error_id, "error_id": error_id})


@app.exception_handler(EntityNotFoundError)
async def entity_not_found_handler(request: Request, exc: EntityNotFoundError) -> JSONResponse:
    logger.warning(f"Entity matching failure on {request.url.path}: {exc.message}")
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"error": "EntityNotFound", "message": exc.message, "details": exc.details},
    )


@app.exception_handler(ComplianceViolationError)
async def compliance_error_handler(request: Request, exc: ComplianceViolationError) -> JSONResponse:
    logger.warning(f"Compliance violation on {request.url.path}: {exc.message}")
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"error": "ComplianceViolation", "message": exc.message, "details": exc.details},
    )


@app.exception_handler(BridgeBaseException)
async def bridge_base_handler(request: Request, exc: BridgeBaseException) -> JSONResponse:
    logger.error(f"Bridge domain exception on {request.url.path}: {exc.message}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"error": exc.__class__.__name__, "message": exc.message, "details": exc.details},
    )


# Mount API Routers
app.include_router(api_v1_router, prefix="/api/v1")


@app.get("/", tags=["Root"])
async def root():
    """Service landing endpoint with API links."""
    return {
        "service": settings.APP_NAME,
        "version": "2.0.0",
        "docs": "/docs",
        "health": "/api/v1/health",
        "auth": "/api/v1/auth/login",
        "status": "online",
        "facilities": list(settings.FACILITIES.keys()),
        "currencies": settings.SUPPORTED_CURRENCIES,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, reload=settings.DEBUG)
