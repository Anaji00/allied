"""About how much typing the app saved (managers only). A checklist step the app has prepared (done) counts as prepared; a step still open counts as still to be typed by hand. The minutes per step are
an estimate kept in the setting TIME_SAVED_MINUTES (editable). Wording is always "about"; there is no money here. Reading only."""
import json
import threading
import time
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core import memo
from app.core.logging import logger


def _minutes() -> Dict[str, int]:
    try:
        raw = json.loads(settings.TIME_SAVED_MINUTES or "{}")
        return {str(k): max(0, int(v)) for k, v in raw.items() if isinstance(v, (int, float))}
    except (ValueError, TypeError):
        return {}


def _say(minutes: int) -> str:
    if minutes <= 0:
        return "nothing yet"
    h, m = divmod(minutes, 60)
    return f"about {h} hour{'s' if h != 1 else ''}" + (f" {m} minutes" if m else "") if h else f"about {m} minutes"


def for_checklist(checklist: List[Dict[str, Any]]) -> Dict[str, Any]:
    mins = _minutes()
    checklist = [s for s in checklist or [] if s.get("state") != "skipped"]            # a skipped step was never needed: it is neither saved nor still to type
    done = [s for s in checklist or [] if s.get("state") == "done"]
    todo = [s for s in checklist or [] if s.get("state") != "done"]
    saved = sum(mins.get(s["key"], 0) for s in done)
    left = sum(mins.get(s["key"], 0) for s in todo)
    names = [str(s.get("label") or s.get("key")).strip().lower() for s in done]
    out = {"steps_prepared": len(done), "steps_by_hand": len(todo), "steps_total": len(checklist or []), "prepared": names,
           "text": (f"Prepared for you: {', '.join(names)} ({len(done)} of {len(checklist or [])} steps)" if names else None),                                  # nothing prepared: no text at all, so the screen shows no chip
           "basis": "The steps the app has already done on this job. A step counts as prepared once it is done in the app."}
    if getattr(settings, "TIME_SAVED_SHOW_MINUTES", False):
        out.update(minutes_saved=saved, minutes_still_by_hand=left, text=f"{len(done)} of {len(checklist or [])} steps prepared for you: {_say(saved)} of typing saved.",
                   basis="An estimate: each step's typing time is a setting (TIME_SAVED_MINUTES).")
    return out


_cache: Dict[str, Any] = {"value": None, "at": 0.0, "running": False}
_cache_lock = threading.Lock()


def overall(limit: int = 100) -> Optional[Dict[str, Any]]:
    """The manager's Today figure, kept for TIME_SAVED_KEEP_SECONDS (default 120; 0 = always fresh) because working out every open job's checklist is the slowest part of the day. A first (cold) build runs
    in the background; this call waits up to TIME_SAVED_WAIT_SECONDS (default 1.5) for it and otherwise returns None (the screen simply has no figure yet; the next call has it). An old figure is served
    while a new one is built. An estimate only; no money."""
    keep = float(getattr(settings, "TIME_SAVED_KEEP_SECONDS", 120.0) or 0.0)
    wait = float(getattr(settings, "TIME_SAVED_WAIT_SECONDS", 1.5) or 0.0)
    if keep <= 0:
        return _overall(limit)
    now = time.monotonic()
    with _cache_lock:
        fresh = _cache["value"] is not None and now - _cache["at"] < keep
        if not fresh and not _cache["running"]:
            _cache["running"] = True

            def build() -> None:
                try:
                    v = _overall(limit)
                    with _cache_lock:
                        _cache.update(value=v, at=time.monotonic())
                except Exception as exc:  # noqa: BLE001 - the day works without it
                    logger.warning(f"Time saved: build failed: {type(exc).__name__}")
                finally:
                    with _cache_lock:
                        _cache["running"] = False

            threading.Thread(target=build, daemon=True).start()
    if not fresh and _cache["value"] is None:
        end = time.monotonic() + wait
        while time.monotonic() < end and _cache["value"] is None:
            time.sleep(0.02)
    return _cache["value"]


def reset_cache() -> None:
    with _cache_lock:
        _cache.update(value=None, at=0.0)


@memo.scoped
def _overall(limit: int = 100) -> Dict[str, Any]:
    """Across the open jobs (up to `limit`)."""
    from app.services.coordination import jobs

    prepared = by_hand = saved = 0
    n = 0
    for j in jobs.list_jobs("", "", "", limit, 0)["items"]:
        if j.get("stage") == "CLOSED" or not j.get("checklist"):
            continue
        t = for_checklist(j["checklist"])
        prepared += t["steps_prepared"]
        by_hand += t["steps_by_hand"]
        saved += t.get("minutes_saved", 0)
        n += 1
    out = {"jobs": n, "steps_prepared": prepared, "steps_by_hand": by_hand,
           "text": (f"Across {n} open job{'s' if n != 1 else ''}: {prepared} steps prepared for you, {by_hand} still to do by hand." if prepared else None), "basis": "Counted from the checklists; no minutes and no money."}
    if getattr(settings, "TIME_SAVED_SHOW_MINUTES", False):
        out.update(minutes_saved=saved, text=f"Across {n} open job{'s' if n != 1 else ''}: {prepared} steps prepared for you, {_say(saved)} of typing saved.", basis="An estimate (TIME_SAVED_MINUTES); no money.")
    return out
