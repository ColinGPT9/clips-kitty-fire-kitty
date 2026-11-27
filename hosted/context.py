"""Who a request or a job belongs to, in the hosted web demo (Clips Kitty Fire Kitty).

Everything here is in memory for the life of one process. Nothing in it is
used unless CLIPS_KITTY_HOSTED=1.

    VISITOR          the visitor id of the request or job running now
    current()        that id, or None
    use(visitor)     set it for a block, and put the old value back after
    CLIENT_IP        the outside address of the request an AI Chat tool call
                     came from, so a loopback tool call is charged to it
    use_ip(ip)       set it for a block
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


CLIENT_IP: contextvars.ContextVar[str | None] = contextvars.ContextVar("ck_hosted_client_ip", default=None)


def current() -> str | None:
    return VISITOR.get()


@contextlib.contextmanager
def use(visitor: str | None):
    token = VISITOR.set(visitor)
    try:
        yield visitor
    finally:
        VISITOR.reset(token)


def client_ip() -> str | None:
    return CLIENT_IP.get()


@contextlib.contextmanager
def use_ip(ip: str | None):
    token = CLIENT_IP.set(ip)
    try:
        yield ip
    finally:
        CLIENT_IP.reset(token)


def is_hosted() -> bool:
    return os.environ.get("CLIPS_KITTY_HOSTED") == "1"
