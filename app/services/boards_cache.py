"""The last good copy of the monday boards, kept in one file beside the database.

The boards screen reads an in-memory copy (`boards._mirror`) that is filled only by a successful read of monday. Before this file existed a restart, or a read that
monday refused (HTTP 429), left the copy empty and the screen blank. Now every good read is also saved here, the copy is loaded again when the app starts, and a
screen shows it with its "last read" time while monday is slow. Only what the app already read from monday is stored; nothing is sent anywhere.
"""
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import settings
from app.core.logging import logger

_save_lock = threading.Lock()
_VERSION = 1


def path() -> Optional[Path]:
    """BOARDS_CACHE_PATH, or boards_cache.json in the folder of the database file; None when the database is not a file."""
    custom = str(getattr(settings, "BOARDS_CACHE_PATH", "") or "").strip()
    if custom:
        return Path(custom)
    url = str(settings.DATABASE_URL or "")
    if url.startswith("sqlite:///") and ":memory:" not in url:
        return Path(url[len("sqlite:///"):]).resolve().parent / "boards_cache.json"
    return None


def save(mirror: Dict[str, Dict[str, Any]]) -> bool:
    """Writes the whole copy atomically (a half-written file is never seen). A failure is logged and never stops a read."""
    target = path()
    if target is None:
        return False
    try:
        with _save_lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".boards_cache-", suffix=".tmp", dir=str(target.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"version": _VERSION, "boards": mirror}, fh, ensure_ascii=False, default=str)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        return True
    except Exception as exc:  # noqa: BLE001 - the saved copy is a convenience
        logger.warning(f"Could not save the boards copy: {exc}")
        return False


def load() -> Dict[str, Dict[str, Any]]:
    """The saved copy, or {} when there is none or it cannot be read (then the next good read starts it again)."""
    target = path()
    if target is None or not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        boards = data.get("boards") if isinstance(data, dict) else None
        if not isinstance(boards, dict):
            return {}
        out = {}
        for k, v in boards.items():
            if isinstance(v, dict) and isinstance(v.get("items"), list) and isinstance(v.get("columns"), list):
                v = dict(v)
                v["items"] = [i for i in v["items"] if isinstance(i, dict)]               # a row that is not an object is dropped; the board still loads
                v["columns"] = [c for c in v["columns"] if isinstance(c, dict)]
                out[str(k)] = v
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Could not read the saved boards copy: {exc}")
        return {}
