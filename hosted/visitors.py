"""Visitors, what they own, and the signed media token (hosted mode only).

A visitor is a random 128-bit id the page makes once and keeps in
localStorage. It is a capability: knowing it shows that visitor's videos. It
arrives as `X-CK-Visitor` (32 hex characters). The two media routes cannot
send headers, so there it comes from the `?t=` media token instead.

Ownership is one table this module makes inside state.db. The core schema
(core/state.py) is not touched. A clip's owner is its video's owner; a render
job (which has no video id) is owned through its own row.

    hosted_owners(visitor, video_id, job_id, created_at, note)

`note` is a plain message shown in place of the generic "Cancelled by user",
for example eng:bridge's "Stopped: the page was closed" (set_note()).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from hosted import context

VISITOR_RE = re.compile(r"^[0-9a-f]{32}$")
MEDIA_PATH_RE = re.compile(r"^/media/(?:preview/)?(\d+)$")

MEDIA_TOKEN_S = 2 * 3600

# Per-boot signing key, in memory only.
_MEDIA_KEY = secrets.token_bytes(32)

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


# ---- the table ---------------------------------------------------------------


def ensure_table(d) -> None:
    d.conn.execute(
        """CREATE TABLE IF NOT EXISTS hosted_owners (
               visitor    TEXT NOT NULL,
               video_id   TEXT NOT NULL DEFAULT '',
               job_id     INTEGER,
               created_at REAL NOT NULL,
               note       TEXT NOT NULL DEFAULT ''
           )"""
    )
    d.conn.execute("CREATE INDEX IF NOT EXISTS hosted_owners_video ON hosted_owners(video_id)")
    d.conn.execute("CREATE INDEX IF NOT EXISTS hosted_owners_visitor ON hosted_owners(visitor)")
    d.conn.commit()


def add(d, visitor: str, video_id: str = "", job_id: int | None = None) -> None:
    d.conn.execute(
        "INSERT INTO hosted_owners (visitor, video_id, job_id, created_at, note) VALUES (?, ?, ?, ?, '')",
        (visitor, video_id or "", job_id, time.time()),
    )
    d.conn.commit()


def public_ids() -> set[str]:
    """CK_PUBLIC_VIDEO_IDS: the finished example everyone may open."""
    return {v.strip() for v in os.environ.get("CK_PUBLIC_VIDEO_IDS", "").split(",") if v.strip()}


def video_owner(d, video_id: str) -> str | None:
    row = d.conn.execute(
        "SELECT visitor FROM hosted_owners WHERE video_id = ? AND video_id != '' ORDER BY created_at LIMIT 1",
        (video_id,),
    ).fetchone()
    return row[0] if row else None


def owns_video(d, visitor: str | None, video_id: str) -> bool:
    return bool(visitor) and bool(video_id) and video_owner(d, video_id) == visitor


def can_see_video(d, visitor: str | None, video_id: str) -> bool:
    return video_id in public_ids() or owns_video(d, visitor, video_id)


def clip_video(d, clip_id: int) -> str | None:
    row = d.conn.execute("SELECT video_id FROM clips WHERE id = ?", (clip_id,)).fetchone()
    return row[0] if row else None


def owns_clip(d, visitor: str | None, clip_id: int) -> bool:
    vid = clip_video(d, clip_id)
    return vid is not None and owns_video(d, visitor, vid)


def can_see_clip(d, visitor: str | None, clip_id: int) -> bool:
    vid = clip_video(d, clip_id)
    return vid is not None and can_see_video(d, visitor, vid)


def job_video(d, job_id: int) -> str | None:
    row = d.conn.execute("SELECT video_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return (row[0] or "") if row else None


def owns_job(d, visitor: str | None, job_id: int) -> bool:
    if not visitor:
        return False
    row = d.conn.execute(
        "SELECT 1 FROM hosted_owners WHERE visitor = ? AND job_id = ? LIMIT 1", (visitor, job_id)
    ).fetchone()
    if row:
        return True
    vid = job_video(d, job_id)
    return bool(vid) and owns_video(d, visitor, vid)


def can_see_job(d, visitor: str | None, job_id: int) -> bool:
    if owns_job(d, visitor, job_id):
        return True
    vid = job_video(d, job_id)
    return bool(vid) and vid in public_ids()


def visitor_videos(d, visitor: str) -> list[str]:
    rows = d.conn.execute(
        "SELECT DISTINCT video_id FROM hosted_owners WHERE visitor = ? AND video_id != ''", (visitor,)
    ).fetchall()
    return [r[0] for r in rows]


def active_job(d, visitor: str) -> int | None:
    """The visitor's queued or running job, if any (one at a time each)."""
    row = d.conn.execute(
        """SELECT j.id FROM jobs j
             JOIN hosted_owners h ON (h.job_id = j.id OR (h.video_id != '' AND h.video_id = j.video_id))
            WHERE h.visitor = ? AND j.type = 'process' AND j.status IN ('queued', 'running')
            ORDER BY j.id LIMIT 1""",
        (visitor,),
    ).fetchone()
    return row[0] if row else None


def set_note(d, video_id: str, note: str) -> None:
    """A plain message for this video's job, shown in place of "Cancelled by
    user" (eng:bridge: the page was closed)."""
    d.conn.execute("UPDATE hosted_owners SET note = ? WHERE video_id = ?", (str(note)[:500], video_id))
    d.conn.commit()


def note_for(d, video_id: str) -> str:
    if not video_id:
        return ""
    row = d.conn.execute(
        "SELECT note FROM hosted_owners WHERE video_id = ? AND note != '' LIMIT 1", (video_id,)
    ).fetchone()
    return row[0] if row else ""


def expired(d, older_than_s: float) -> list[tuple[str, str]]:
    """(visitor, video_id) for rows older than this that are not public."""
    cutoff = time.time() - older_than_s
    rows = d.conn.execute(
        "SELECT DISTINCT visitor, video_id FROM hosted_owners WHERE created_at < ?", (cutoff,)
    ).fetchall()
    public = public_ids()
    return [(r[0], r[1]) for r in rows if r[1] not in public]


def forget(d, video_id: str) -> None:
    d.conn.execute("DELETE FROM hosted_owners WHERE video_id = ?", (video_id,))
    d.conn.commit()


def forget_jobs_of(d, video_id: str) -> None:
    """The jobs rows of a deleted video, and its render jobs' ownership rows."""
    job_ids = [r[0] for r in d.conn.execute(
        "SELECT job_id FROM hosted_owners WHERE video_id = ? AND job_id IS NOT NULL", (video_id,)
    ).fetchall()]
    if video_id:
        d.conn.execute("DELETE FROM jobs WHERE video_id = ? AND status NOT IN ('running')", (video_id,))
    for job_id in job_ids:
        d.conn.execute("DELETE FROM jobs WHERE id = ? AND status NOT IN ('running')", (job_id,))
    d.conn.commit()


# ---- the media token ---------------------------------------------------------


def _mac(key: bytes, *parts: str) -> str:
    return hmac.new(key, ".".join(parts).encode(), hashlib.sha256).hexdigest()


# A token names its visitor by a handle, never the id itself: a shared clip or
# download link must not carry the id that unlocks the visitor's videos, runs
# and AI Chat. The handle is a keyed hash of the id (the key is per boot), and
# this map turns it back. Oldest handles go first past HANDLES_MAX.
HANDLES_MAX = 100_000
_handles: dict[str, str] = {}
_handles_lock = threading.Lock()


def _handle(visitor: str) -> str:
    handle = _mac(_MEDIA_KEY, "handle", visitor)[:32]
    with _handles_lock:
        if handle not in _handles:
            while len(_handles) >= HANDLES_MAX:
                _handles.pop(next(iter(_handles)), None)
            _handles[handle] = visitor
    return handle


def media_token(visitor: str, *, now: float | None = None) -> str:
    """`<handle>.<exp>.<mac>`, valid 2 h, per visitor (not per clip), so the
    page's mediaUrl() can stay synchronous. The handle is opaque."""
    exp = str(int((now or time.time()) + MEDIA_TOKEN_S))
    handle = _handle(visitor)
    return f"{handle}.{exp}.{_mac(_MEDIA_KEY, handle, exp)}"


def media_visitor(token: str | None, *, now: float | None = None) -> str | None:
    """The visitor a media token was made for, or None if it is not valid."""
    try:
        handle, exp, mac = str(token or "").split(".")
    except ValueError:
        return None
    if not VISITOR_RE.match(handle) or not exp.isdigit():
        return None
    if int(exp) < (now or time.time()):
        return None
    if not hmac.compare_digest(mac, _mac(_MEDIA_KEY, handle, exp)):
        return None
    return _handles.get(handle)


# ---- request helpers ---------------------------------------------------------


def header(scope, name: str) -> str:
    want = name.lower().encode()
    for key, value in scope.get("headers") or []:
        if key == want:
            return value.decode("latin-1")
    return ""


def is_loopback(scope) -> bool:
    client = scope.get("client") or ("", 0)
    return str(client[0]) in LOOPBACK


def is_internal(scope) -> bool:
    """A loopback request that carries this boot's internal secret: one of the
    MCP tools calling the engine. Caddy strips X-CK-Internal from outside."""
    if not is_loopback(scope):
        return False
    sent = header(scope, "x-ck-internal")
    return bool(sent) and hmac.compare_digest(sent, context.INTERNAL_SECRET)


def client_ip(scope) -> str:
    """The visitor's address. Caddy, on 127.0.0.1, appends the real one to
    X-Forwarded-For; it is trusted only from loopback, and only its last
    entry (the one Caddy wrote)."""
    client = scope.get("client") or ("", 0)
    host = str(client[0])
    if is_internal(scope):
        # An AI Chat tool call: the outside address of the page's /mcp
        # request, which server.mcp sends beside the internal secret.
        sent = header(scope, "x-ck-client-ip").strip()
        if sent:
            return sent
    if host in LOOPBACK:
        forwarded = header(scope, "x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[-1].strip() or host
    return host


async def send_json(send, status: int, body: dict, extra_headers: list | None = None) -> None:
    raw = json.dumps(body).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode()),
                    *(extra_headers or [])],
    })
    await send({"type": "http.response.body", "body": raw})


class VisitorMiddleware:
    """Checks X-CK-Visitor and sets hosted.context.VISITOR for the request.
    A pure ASGI layer, so the ContextVar reaches sync routes in the threadpool."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        visitor = scope.get("ck_media_visitor") or None
        if visitor is None:
            sent = header(scope, "x-ck-visitor").strip().lower()
            if sent:
                if not VISITOR_RE.match(sent):
                    return await send_json(send, 400, {"detail": "This page's visitor id is not valid. Reload the page."})
                visitor = sent
        scope["ck_visitor"] = visitor
        with context.use(visitor):
            await self.app(scope, receive, send)
