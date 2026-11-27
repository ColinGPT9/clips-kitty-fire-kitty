"""Who a request or a job belongs to, in the hosted web demo (Clips Kitty Fire Kitty).

Everything here is in memory for the life of one process. Nothing in it is
used unless CLIPS_KITTY_HOSTED=1.

    VISITOR          the visitor id of the request or job running now
    current()        that id, or None
    use(visitor)     set it for a block, and put the old value back after
    INTERNAL_SECRET  a per-boot random string that only this process knows;
                     the MCP tools send it on their loopback requests so the
                     hosted guard can tell them from an outside request
    is_hosted()      True only when CLIPS_KITTY_HOSTED is "1"
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import secrets

VISITOR: contextvars.ContextVar[str | None] = contextvars.ContextVar("ck_hosted_visitor", default=None)

# Made once at import, kept in memory only, never written or logged.
INTERNAL_SECRET: str = secrets.token_urlsafe(32)


def current() -> str | None:
    return VISITOR.get()


@contextlib.contextmanager
def use(visitor: str | None):
    token = VISITOR.set(visitor)
    try:
        yield visitor
    finally:
        VISITOR.reset(token)


def is_hosted() -> bool:
    return os.environ.get("CLIPS_KITTY_HOSTED") == "1"
