"""Rate limits for the hosted demo (design section 4, "Limits").

In-memory counters in one process; a restart resets them, which is fine for a
demo. Every number can be changed in the environment: CK_LIMIT_<KIND> for a
count (CK_LIMIT_RUN_IP=8), and the plain settings below for the rest.

    allow(kind, key) -> bool   True and counted, or False when over the limit
    peek(kind, key)  -> bool   would allow() say yes (counts nothing)
    room(kind, key)  -> int    how many more allow() would say yes to
    hit(kind, key)             count one without asking (wrong passphrases)
    take(kind, key, n) -> bool True and n counted at once, or False and none
    render_slot()              one animation render at a time, server-wide
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import threading
import time
from collections import deque

HOUR = 3600
DAY = 24 * HOUR

# kind: (count, window in seconds)
DEFAULTS: dict[str, tuple[int, int]] = {
    "box_message": (30, HOUR),    # /mcp tools/call per visitor (eng:bridge counts)
    "animation": (3, DAY),        # made animations per visitor
    "clip_render": (12, DAY),     # re-renders per visitor (add/remove animation)
    "upload_ip": (3, DAY),        # uploads per IP (a visitor id is self-made)
    "run_visitor": (3, DAY),      # runs per visitor
    "run_ip": (8, DAY),           # runs per IP
    "owner_try_ip": (5, HOUR),    # wrong owner passphrases per IP
    "publish_plan": (30, HOUR),   # YouTube plan previews per visitor (page calls)
    "owner_upload": (10, HOUR),   # the owner's YouTube uploads (100 a day is Google's)
}


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def upload_max_bytes() -> int:
    return _int_env("CK_UPLOAD_MAX_MB", 500) * 1024 * 1024


def upload_max_seconds() -> int:
    return _int_env("CK_UPLOAD_MAX_SECONDS", 600)


def min_free_bytes() -> int:
    return _int_env("CK_MIN_FREE_GB", 20) * 1024 ** 3


def max_waiting() -> int:
    """Jobs waiting in total before a new run is refused as busy."""
    return _int_env("CK_MAX_WAITING", 5)


def limit(kind: str) -> tuple[int, int]:
    count, window = DEFAULTS[kind]
    return _int_env(f"CK_LIMIT_{kind.upper()}", count), window


_lock = threading.Lock()
_hits: dict[tuple[str, str], deque] = {}


def _window(kind: str, key: str, now: float) -> deque:
    _, window = limit(kind)
    q = _hits.setdefault((kind, str(key)), deque())
    while q and q[0] <= now - window:
        q.popleft()
    return q


def peek(kind: str, key: str) -> bool:
    with _lock:
        count, _ = limit(kind)
        return len(_window(kind, key, time.time())) < count


def room(kind: str, key: str) -> int:
    with _lock:
        count, _ = limit(kind)
        return max(0, count - len(_window(kind, key, time.time())))


def hit(kind: str, key: str) -> None:
    with _lock:
        now = time.time()
        _window(kind, key, now).append(now)


def allow(kind: str, key: str) -> bool:
    with _lock:
        count, _ = limit(kind)
        now = time.time()
        q = _window(kind, key, now)
        if len(q) >= count:
            return False
        q.append(now)
        return True


def take(kind: str, key: str, n: int) -> bool:
    """Count n at once if all n fit, under one lock (no race between two
    requests); otherwise count none and return False."""
    with _lock:
        count, _ = limit(kind)
        now = time.time()
        q = _window(kind, key, now)
        if len(q) + n > count:
            return False
        q.extend([now] * n)
        return True


def reset() -> None:
    """For tests."""
    with _lock:
        _hits.clear()


class Busy(Exception):
    """Another animation is rendering right now."""


_render = threading.Semaphore(1)
# Set while this request or job already holds the slot, so a nested
# render_slot() in the same context (the guard around the route, the route's
# own render) does not wait on itself.
_holding: contextvars.ContextVar[bool] = contextvars.ContextVar("ck_render_slot", default=False)


@contextlib.contextmanager
def render_slot(wait: float = 0.0):
    """One animation render at a time across the server. Raises Busy when the
    slot is not free within `wait` seconds. Re-entrant within one context."""
    if _holding.get():
        yield
        return
    got = _render.acquire(timeout=wait) if wait > 0 else _render.acquire(blocking=False)
    if not got:
        raise Busy("Another animation is being made right now. Try again in a minute.")
    token = _holding.set(True)
    try:
        yield
    finally:
        _holding.reset(token)
        _render.release()
