"""GET /admin/health and the restore guide. Reading only: nothing here runs a restore, writes a file or reaches monday or Sage. Each check is green, amber or red with one plain line on how to fix it."""
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

from app.config import settings
from app.core.database import SessionLocal

ORDER = {"green": 1, "amber": 2, "red": 3}


def _item(key: str, label: str, tone: str, text: str, fix: str = "") -> Dict[str, Any]:
    return {"key": key, "label": label, "tone": tone, "text": text, "fix": fix if tone != "green" else ""}


def _mb(n: Any) -> str:
    return f"{float(n or 0) / 1_048_576:,.1f} MB"


def _backup() -> List[Dict[str, Any]]:
    from app.services import backups

    b = backups.plain_text()
    items = backups.listing()
    newest = items[0] if items else None
    tone = {"ok": "green", "stale": "amber", "failed": "red", "none": "red"}.get(b.get("state"), "amber")
    size = f" ({_mb(newest.get('size') or newest.get('bytes'))})" if newest and (newest.get("size") or newest.get("bytes")) else ""
    out = [_item("backup", "Backups", tone, b["text"] + size, "Run a backup from the System page, then read the line again. If it keeps failing, check free disk space.")]
    c = backups.copy_line()
    ctone = {"made": "green", "not_set_up": "amber", "not_made": "red"}.get(c.get("state"), "amber")
    out.append(_item("backup_copy", "Second copy of the backup", ctone, c["text"], "Set BACKUP_COPY_DIR to another disk or a synced folder, and make sure it can be written to."))
    return out


def _monday() -> List[Dict[str, Any]]:
    from app.services import monday_throttle
    from app.services.coordination import boards

    out: List[Dict[str, Any]] = []
    try:
        reads = [boards.last_read(b["read_at"]) for b in boards.boards()]
        ages = [r["minutes_ago"] for r in reads if r["minutes_ago"] is not None]
        worst = max(ages) if ages else None
        tone = "amber" if not reads else "red" if worst is None or worst > 1440 else "amber" if worst > 120 else "green"
        text = "No monday board has been read yet." if not reads else "monday was never read." if worst is None else f"The oldest monday board was read {worst} minutes ago."
    except Exception:  # noqa: BLE001
        tone, text = "amber", "monday's last read could not be worked out."
    out.append(_item("monday_read", "monday: last read", tone, text, "Open the boards page and press refresh; if it fails, check the monday token and that read-only mode is on."))
    try:
        st = monday_throttle.status() if hasattr(monday_throttle, "status") else {}
    except Exception:  # noqa: BLE001
        st = {}
    throttled = bool(st.get("slow"))
    out.append(_item("monday_throttle", "monday: rate limit", "amber" if throttled else "green", "monday is slowing us down right now." if throttled else "monday is not limiting us.", "Wait a few minutes; the app retries on its own."))
    safe = bool(settings.MONDAY_READ_ONLY) and bool(settings.MONDAY_SIMULATION_MODE)
    out.append(_item("monday_safe", "monday: write protection", "green" if settings.MONDAY_READ_ONLY else "red", "monday is read-only: the app cannot change any board." if settings.MONDAY_READ_ONLY
                     else "monday writes are ALLOWED." + ("" if safe else " Simulation is off too."), "Set MONDAY_READ_ONLY=True in .env and restart."))
    try:
        from app.services import jobs_board

        m = jobs_board.LAST_MIRROR
        on = bool(getattr(settings, "MONDAY_AUTO_SYNC_JOBS", False))
        text = (f"The automatic mirror is {'on' if on else 'off'}. " + (f"Last run {m['at'][:16].replace('T', ' ')} UTC ({m['how']}): {m['created']} job(s) made, {m['updated']} updated; {m['auto_total']} made automatically since the app started." if m else "It has not run since the app started."))
        out.append(_item("monday_mirror", "monday: jobs mirrored", "green", text))
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services import job_checklist
        from app.services.coordination import jobs
        from app.core.database import SessionLocal
        from app.models.db_models import PurchaseOrderDB

        if job_checklist.gate_on():
            with SessionLocal() as db:
                draft_jobs = {r[0] for r in db.query(PurchaseOrderDB.job_id).filter(PurchaseOrderDB.status == "DRAFT")}
            blocked = []
            for jid in sorted(draft_jobs):
                try:
                    v = jobs.get(jid)
                except Exception:  # noqa: BLE001
                    continue
                if not job_checklist.customer_po_in(v.get("done")):
                    blocked.append(v["ref"])
            if blocked:
                text = (f"The customer's PO comes before the vendor's PO. {len(blocked)} job(s) have a vendor PO draft but no customer PO yet, so a manager's approval is refused until it is recorded "
                        f"(or a manager gives a written reason): " + ", ".join(blocked[:15]) + ("..." if len(blocked) > 15 else "") + ".")
            else:
                text = "The customer's PO comes before the vendor's PO. No vendor PO draft is waiting on a missing customer PO."
            out.append(_item("customer_po_gate", "Customer PO before vendor PO", "amber" if blocked else "green", text,
                             "Record the customer's PO on each job (Make the job), or have a manager approve with a reason. The rule is REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO." if blocked else ""))
        else:
            out.append(_item("customer_po_gate", "Customer PO before vendor PO", "amber", "The rule is switched off (REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO), so a vendor PO can be approved before the customer's PO.", "Ask the person who runs the server to switch REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO back on, or keep it off on purpose."))
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services import monday_push

        n = monday_push.staged_counts()["total"]
        out.append(_item("staged_changes", "monday: changes waiting", "amber" if n else "green", f"{n} change{'s' if n != 1 else ''} staged for monday and not yet pushed." if n else "No change is waiting to be pushed to monday.",
                         "Open the boards page, check the staged changes, and have a manager push or undo them." if n else ""))
    except Exception:  # noqa: BLE001
        out.append(_item("staged_changes", "monday: changes waiting", "amber", "The staged-change count could not be worked out.", "Open the boards page."))
    return out


def _disk() -> List[Dict[str, Any]]:
    from app.core.database import _get_db_url

    path = Path(".")
    url = _get_db_url()
    if url.startswith("sqlite:///"):
        path = Path(url.replace("sqlite:///", "", 1)).resolve().parent
    try:
        u = shutil.disk_usage(path if path.exists() else Path("."))
    except OSError:
        return [_item("disk", "Disk space", "amber", "Disk space could not be read.", "Check the server's disk.")]
    free_gb, pct = u.free / 1e9, u.free / u.total * 100 if u.total else 0
    tone = "red" if free_gb < 2 or pct < 3 else "amber" if free_gb < 10 or pct < 10 else "green"
    return [_item("disk", "Disk space", tone, f"{free_gb:,.1f} GB free ({pct:.0f}% of the disk).", "Free some space: old backups, exports and logs are the usual cause.")]


def _queues() -> List[Dict[str, Any]]:
    from app.models.db_models import AssistantActionDB, ExceptionDB, OutboundMailDB

    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with SessionLocal() as db:
        drafts = db.query(AssistantActionDB).filter(AssistantActionDB.status == "PENDING").count()
        exc = db.query(ExceptionDB).filter(ExceptionDB.status == "OPEN").count()
        failed = db.query(OutboundMailDB).filter(OutboundMailDB.status == "FAILED", OutboundMailDB.created_at >= since).count()
    return [
        _item("queue_drafts", "Drafts waiting for a person", "green" if drafts < 20 else "amber" if drafts < 60 else "red", f"{drafts} draft(s) are waiting for someone's OK.", "Open the inbox and approve or dismiss the oldest ones."),
        _item("queue_exceptions", "Exception queue", "green" if exc < 10 else "amber" if exc < 40 else "red", f"{exc} open exception(s).", "Work through the exceptions page, oldest first."),
        _item("failed_jobs", "Failed sends today", "green" if failed == 0 else "amber" if failed < 5 else "red", "No email failed today." if failed == 0 else f"{failed} email(s) failed to send today.", "Open the outbound mail log, read the reason, fix the address or the mail settings."),
    ]


def _flags() -> List[Dict[str, Any]]:
    prod = settings.is_production
    funnel = bool(settings.PUBLIC_FUNNEL)
    docs = bool(settings.api_docs_on)
    return [
        _item("api_docs", "API docs page", "red" if (docs and funnel) else "amber" if (docs and prod) else "green", "The API docs page is ON." if docs else "The API docs page is off.",
              "Set API_DOCS_ENABLED=False in .env (it is off by default in production) and restart."),
        _item("app_env", "Production mode", "red" if (funnel and not prod) else "amber" if not prod else "green", f"APP_ENV is {settings.APP_ENV}." + (" The app is reachable from the internet." if funnel else ""),
              "Set APP_ENV=production in .env and restart before anyone outside can reach the app."),
        _item("funnel", "Reachable from the internet", "amber" if funnel else "green", "PUBLIC_FUNNEL is on: the app is public." if funnel else "The app is not marked as public.", "Only keep PUBLIC_FUNNEL on when the System page checks all pass."),
    ]


def _today_cache() -> List[Dict[str, Any]]:
    on = float(getattr(settings, "TODAY_CACHE_SECONDS", 0) or 0) > 0
    return [_item("today_cache", "Today speed (cache)", "green" if on else "amber",
                  f"Today, Chase and the header counts are kept {settings.TODAY_CACHE_SECONDS} seconds, so a screen does not wait for a full rebuild." if on
                  else "The Today cache is OFF: every Today, Chase and header call rebuilds from scratch, which takes seconds on a big database.",
                  "Remove TODAY_CACHE_SECONDS from .env (the default is 20) or set it above 0, then restart the app.")]


def health() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for fn in (_backup, _monday, _disk, _queues, _flags, _today_cache):
        try:
            items.extend(fn())
        except Exception as exc:  # noqa: BLE001 - one broken check never hides the rest
            items.append(_item(fn.__name__.strip("_"), fn.__name__.strip("_").title(), "amber", f"This check could not run ({type(exc).__name__}).", "Look at the server log."))
    overall = max((i["tone"] for i in items), key=lambda t: ORDER[t], default="green")
    return {"overall": overall, "counts": {t: sum(1 for i in items if i["tone"] == t) for t in ORDER}, "items": items, "as_of": datetime.now(timezone.utc).isoformat()}


def restore_guide() -> Dict[str, Any]:
    """The last backup and the exact steps to put it back. Steps only: the app never restores from the screen."""
    from app.services import backups

    items = backups.listing()
    newest = items[0] if items else None
    folder = str(backups.folder())
    name = newest["name"] if newest and newest.get("name") else "allied-YYYYMMDD-HHMMSS.db"
    copy = backups.copy_dir()
    steps = [
        "Do this only if the live database is damaged or wrong. If you are not sure, stop and call whoever looks after the server.",
        "Tell everyone to stop using the app. Then stop the app (close its window or stop its service).",
        f"Keep the current file: copy data/allied_enterprise.db to a new name such as data/allied_enterprise.damaged.db. Never delete it.",
        f"Choose the backup: {name} in {folder}" + (f" (a second copy is in {copy})" if copy else " (no second copy is set up)") + ".",
        f"Copy that backup file over data/allied_enterprise.db. Also delete any allied_enterprise.db-wal and allied_enterprise.db-shm files next to it, so old half-written changes are not replayed.",
        "Start the app. Open the System page and read the health lines; the backup line should be green.",
        "Check a few things you know: the newest job, the newest quote request, a purchase order. Anything entered after the backup time is gone and must be entered again.",
        "Tell everyone it is back, and which hours of work to re-enter.",
    ]
    return {"newest_backup": newest, "backup_folder": folder, "second_copy_folder": str(copy) if copy else None, "summary": backups.plain_text()["text"], "steps": steps,
            "warning": "This page only explains. The app never restores a backup by itself or from a button.", "restores_from_the_screen": False}
