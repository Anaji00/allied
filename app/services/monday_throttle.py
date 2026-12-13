"""One shared cool-down for monday READS.

monday limits how fast an account may ask (HTTP 429 with a Retry-After, or a GraphQL limit error). Every part of the app that reads monday (the change check,
the hourly full read, the board screens, event processing) used to retry on its own, one after another, so a throttled account was asked again and again
in a burst. Now the first limit that is not cleared by the client's own short retries starts ONE cool-down for the whole app: until it ends, reads do not go
out at all (they fail at once with a plain sentence, or are skipped by the background steps) and the screens show the saved copy of the boards.

Writes never come here: the read-only switch and the push queue are untouched. Nothing is stored; a restart forgets the cool-down (the next read finds out).
"""
import contextlib
import contextvars
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

MIN_WAIT = 30.0          # the first cool-down, seconds (or monday's own Retry-After when it asks for more)
MAX_WAIT = 600.0         # never longer than ten minutes: monday's per-minute limits reset sooner than that

_lock = threading.Lock()
_until = 0.0             # time.monotonic() when reads may start again
_until_wall: Optional[datetime] = None
_strikes = 0
_reason = ""


def note_limit(retry_after: float = 0.0, reason: str = "") -> float:
    """monday said slow down (and the client's own retries did not clear it). Starts or extends the cool-down; each consecutive limit doubles it. Returns the seconds."""
    global _until, _until_wall, _strikes, _reason
    with _lock:
        _strikes += 1
        wait = min(MAX_WAIT, max(float(retry_after or 0.0), MIN_WAIT * (2 ** min(_strikes - 1, 30))))
        now = time.monotonic()
        if now + wait > _until:
            _until = now + wait
            _until_wall = datetime.now(timezone.utc) + timedelta(seconds=wait)
        _reason = reason[:200]
        return wait


def note_ok() -> None:
    """A read went through: the strike count starts over (an running cool-down still runs out first)."""
    global _strikes
    with _lock:
        _strikes = 0


def remaining() -> float:
    with _lock:
        return max(0.0, _until - time.monotonic())


def retry_at() -> Optional[datetime]:
    with _lock:
        return _until_wall if _until - time.monotonic() > 0 else None


def status() -> Dict[str, Any]:
    """For the screens: is monday slow right now, and when will the app ask again."""
    left = remaining()
    at = retry_at()
    return {"slow": left > 0, "retry_at": at.isoformat() if at else None, "retry_in_seconds": int(left) if left > 0 else 0, "reason": _reason if left > 0 else "",
            "message": f"monday is slow right now, so the app is showing the last copy it saved and will ask again in about {int(left // 60) + 1} minute(s)." if left > 0 else ""}


_interactive = contextvars.ContextVar("monday_interactive", default=False)


@contextlib.contextmanager
def interactive():
    """Marks the code inside as a person's request. It never sleeps through monday's retries: one try, and if monday says slow down it fails at once and the
    screen shows the saved copy. Background steps (the worker's timed reads) are not marked and keep the client's patient retries."""
    token = _interactive.set(True)
    try:
        yield
    finally:
        _interactive.reset(token)


def is_interactive() -> bool:
    return bool(_interactive.get())


def reset() -> None:
    """For tests."""
    global _until, _until_wall, _strikes, _reason
    with _lock:
        _until, _until_wall, _strikes, _reason = 0.0, None, 0, ""
