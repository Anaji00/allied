"""The optional near-live copy of the database (Litestream running beside the backend). This module only LOOKS at the replica folder: it never opens the database and never writes anywhere.

Litestream keeps its copy as files (snapshots and write-ahead-log pieces) under the replica folder. The newest of those files shows how recent the copy is, so "how old is the replica" is
answered without Litestream itself. A folder with no files at all means it has never replicated."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import settings


def _newest(root: Path, limit: int = 200000) -> Optional[float]:
    """Modification time of the newest file under the folder (None when there is none or it cannot be read)."""
    newest: Optional[float] = None
    seen = 0
    try:
        for p in root.rglob("*"):
            seen += 1
            if seen > limit:
                break
            try:
                if p.is_file():
                    m = p.stat().st_mtime
                    if newest is None or m > newest:
                        newest = m
            except OSError:
                continue
    except OSError:
        return None
    return newest


def status(now: Optional[datetime] = None) -> Dict[str, Any]:
    """{configured, ok, state, newest_at, age_minutes, limit_minutes, note}. state: off | never | fresh | behind | unreadable."""
    limit = max(1, int(settings.LITESTREAM_MAX_AGE_MINUTES or 15))
    raw = str(settings.LITESTREAM_REPLICA_DIR or "").strip()
    if not raw:
        return {"configured": False, "ok": False, "state": "off", "newest_at": None, "age_minutes": None, "limit_minutes": limit,
                "note": "No live copy is set up. The nightly backups still run; a live copy adds a copy that is minutes old instead of a day old."}
    root = Path(raw)
    try:
        inside = root.resolve().is_relative_to(Path(settings.DB_DIR).resolve())
    except (OSError, ValueError):
        inside = False
    if inside:                                                  # a copy on the same disk and inside the data folder is no protection, and Litestream would copy itself
        return {"configured": True, "ok": False, "state": "unsafe", "newest_at": None, "age_minutes": None, "limit_minutes": limit,
                "note": "The live copy folder is inside the data folder. Choose a folder on another disk or share."}
    if not root.is_dir():
        return {"configured": True, "ok": False, "state": "unreadable", "newest_at": None, "age_minutes": None, "limit_minutes": limit,
                "note": "The live copy folder cannot be opened. Check that the disk or share is connected."}
    m = _newest(root)
    if m is None:
        return {"configured": True, "ok": False, "state": "never", "newest_at": None, "age_minutes": None, "limit_minutes": limit,
                "note": "The live copy folder is empty: nothing has been copied yet. Check that the replica service is running."}
    at = datetime.fromtimestamp(m, tz=timezone.utc)
    age = max(0.0, ((now or datetime.now(timezone.utc)) - at).total_seconds() / 60.0)
    ok = age <= limit
    return {"configured": True, "ok": ok, "state": "fresh" if ok else "behind", "newest_at": at.isoformat(), "age_minutes": round(age, 1), "limit_minutes": limit,
            "note": "The live copy is up to date." if ok else f"The live copy is {int(age)} minutes old (limit {limit}). The replica service may have stopped."}
