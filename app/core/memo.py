"""A tiny shared memo for answers many jobs ask for again and again inside one Today build (who the staff are, who a draft waits on, the "please quote" drafts). Kept for a few seconds and dropped by any write
(the Today cache's write generation). Off when TODAY_CACHE_SECONDS is 0 (the tests), so a test that writes straight through the services always reads fresh data."""
import contextlib
import contextvars
import copy
import threading
import time
from typing import Any, Callable, Dict, Tuple

from app.config import settings

_lock = threading.Lock()
_kept: Dict[str, Tuple[int, float, Any]] = {}


_scope: "contextvars.ContextVar[Any]" = contextvars.ContextVar("memo_scope", default=None)


@contextlib.contextmanager
def scope():
    """One screen build (a Today, Chase or counts call): answers asked for again inside it are worked out once, even when the longer memo is off (the tests). It ends with the build, so a write
    made afterwards is always read fresh. Nested scopes share the outer one."""
    if _scope.get() is not None:
        yield
        return
    token = _scope.set({})
    try:
        yield
    finally:
        _scope.reset(token)


def kept(key: str, fn: Callable[[], Any], ttl: float = 4.0, readonly: bool = False) -> Any:
    from app.services import today_cache

    sc = _scope.get()
    if sc is not None:
        if key not in sc:
            sc[key] = fn() if readonly else copy.deepcopy(fn())
        return sc[key] if readonly else copy.deepcopy(sc[key])          # readonly: the caller promises not to change it (a big list read once per build)
    if not int(getattr(settings, "TODAY_CACHE_SECONDS", 0) or 0):
        return fn()
    gen = today_cache._global_gen
    with _lock:
        hit = _kept.get(key)
        if hit and hit[0] == gen and time.monotonic() - hit[1] < ttl:
            return copy.deepcopy(hit[2])
    value = fn()
    with _lock:
        _kept[key] = (gen, time.monotonic(), copy.deepcopy(value))
    return value


def scoped(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run `fn` inside one `scope()`."""
    import functools

    @functools.wraps(fn)
    def inner(*a: Any, **k: Any) -> Any:
        with scope():
            return fn(*a, **k)

    return inner
