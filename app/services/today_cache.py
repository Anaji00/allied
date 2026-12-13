"""Today and the needs-you count are built from many sources, and on a big database that takes seconds. This keeps the last good answer per person and serves it at once while a fresh one is built in the
background (stale-while-revalidate), so a screen never waits and never says "all clear" for something that has not been worked out yet.
Every answer carries `computed_at` (when it was built) and `partial`: true only when nothing has been built yet and the first build is still running; then the lists are empty and `loading` is true,
so a screen shows "loading", not "all clear". TODAY_CACHE_SECONDS=0 turns the cache off (every call builds its own answer, as the tests do). Reads only; nothing is written."""
import copy
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Tuple

from app.config import settings
from app.core.logging import logger

_lock = threading.Lock()
_state: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
_gen: Dict[Tuple[str, str, str], int] = {}
_global_gen = 0
_threads: Dict[Tuple[str, str, str], threading.Thread] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def mark_dirty() -> None:
    """A write happened: every kept answer is out of date, but the last good one is KEPT so the screen never goes blank. The next call rebuilds and waits a short while (TODAY_AFTER_WRITE_SECONDS)
    for the fresh answer; if the build is slower than that it serves the last good answer flagged stale, and `scanning` turns false as soon as the build ends."""
    global _global_gen
    with _lock:
        _global_gen += 1                                          # a build already under way started before this write: its answer is thrown away
        for cur in _state.values():
            cur["dirty"], cur["running"] = True, False            # so the next call starts a new build (a discarded one never clears its own flag)


def clear() -> None:
    global _global_gen
    with _lock:
        _state.clear()
        _gen.clear()
        _global_gen += 1


def _build(key: Tuple[str, str, str], fn: Callable[[], Dict[str, Any]], gen: Tuple[int, int]) -> None:
    try:
        value = fn()
        with _lock:
            if (_global_gen, _gen.get(key, 0)) != gen:
                return                                              # invalidated while building: do not overwrite fresh state with stale data
            _state[key] = {"value": value, "at": time.monotonic(), "computed_at": _now_iso(), "running": False}
    except Exception as exc:  # noqa: BLE001 - keep serving the last good answer
        logger.warning(f"Today cache: build failed for {key[0]}: {type(exc).__name__}")
        with _lock:
            if (_global_gen, _gen.get(key, 0)) != gen:
                return
            cur = _state.get(key) or {}
            cur["running"] = False
            _state[key] = cur


def invalidate(user: Dict[str, Any]) -> None:
    """Forget this person's cached answers so the next call builds fresh (a screen's Refresh)."""
    who = str(user.get("email") or "").lower()
    with _lock:
        for k in [k for k in set(_state) | set(_gen) if k[1] == who]:
            _state.pop(k, None)
            _gen[k] = _gen.get(k, 0) + 1


def serve(kind: str, user: Dict[str, Any], fn: Callable[[], Dict[str, Any]], empty: Dict[str, Any], refresh: bool = False) -> Dict[str, Any]:
    if refresh:
        invalidate(user)
    out = _serve(kind, user, fn, empty)
    out["as_of"] = out.get("computed_at")
    out["scanning"] = bool(out.get("stale") or out.get("loading") or out.get("partial"))        # true while a rebuild is under way: say "Checking", never "All clear"
    return out


def _serve(kind: str, user: Dict[str, Any], fn: Callable[[], Dict[str, Any]], empty: Dict[str, Any]) -> Dict[str, Any]:
    """The answer of fn() for this person, cached for TODAY_CACHE_SECONDS. `empty` is the shape to return while the very first build is still running."""
    ttl = float(getattr(settings, "TODAY_CACHE_SECONDS", 20) or 0)
    if ttl <= 0:
        out = fn()
        out["computed_at"], out["partial"] = _now_iso(), False
        return out
    key = (kind, str(user.get("email") or "").lower(), str(user.get("role") or "").upper())
    with _lock:
        cur = _state.get(key)
        now_m = time.monotonic()
        dirty = bool(cur and cur.get("dirty") and cur.get("value") is not None)
        fresh = bool(cur and cur.get("value") is not None and now_m - cur["at"] < ttl and not dirty)
        start = not fresh and not (cur and cur.get("running"))
        gen = (_global_gen, _gen.get(key, 0))
        if start:
            _state[key] = {**(cur or {}), "running": True}
        val = cur.get("value") if cur else None
        computed_at = cur.get("computed_at") if cur else None
        is_stale = bool(cur and (now_m - cur.get("at", 0.0) >= ttl or dirty))
    worker = None
    if start:
        worker = threading.Thread(target=_build, args=(key, fn, gen), daemon=True)
        worker.start()                                                                              # started BEFORE it is shared: another call must never join a thread that has not started
        with _lock:
            _threads[key] = worker
    if val is not None and dirty:
        wait_for = worker or _threads.get(key)
        if wait_for is not None:
            wait_for.join(float(getattr(settings, "TODAY_AFTER_WRITE_SECONDS", 8.0)))            # after a click the screen gets the fresh answer if it can be built in a few seconds
            with _lock:
                cur = _state.get(key)
                if cur and cur.get("value") is not None and not cur.get("dirty") and not cur.get("running"):
                    val, computed_at, is_stale = cur["value"], cur.get("computed_at"), False
    if val is not None:
        out = copy.deepcopy(val)
        out["computed_at"], out["partial"], out["stale"] = computed_at, False, is_stale
        return out
    if worker is not None:
        worker.join(float(getattr(settings, "TODAY_FIRST_BUILD_SECONDS", 2.5)))                      # the first build gets a short budget
        with _lock:
            cur = _state.get(key)
            val = cur.get("value") if cur else None
            computed_at = cur.get("computed_at") if cur else None
        if val is not None:
            out = copy.deepcopy(val)
            out["computed_at"], out["partial"], out["stale"] = computed_at, False, False
            return out
    out = copy.deepcopy(empty)
    out["computed_at"], out["partial"], out["loading"] = None, True, True
    return out
