"""Posting straight to YouTube Shorts on the web version, with YouTube's own API.

The upload itself is the desktop app's: publish/youtube_shorts.py (the
YouTube Data API v3, resumable upload, privacy read back), run by the
PublishWorker through POST /publish/plan/execute. This module holds only
what the web version adds around it:

  * the plain words shown when posting is not ready (no sign-in, an expired
    one, today's quota used up);
  * whether an owner click would upload right now (readiness);
  * what a visitor may see of GET /youtube/status (nothing about the channel);
  * when the owner's sign-in expires. deploy/youtube-connect.sh records it:
    Google ends a sign-in to a consent screen in Testing mode after 7 days.

The sign-in is made only on the server, by the owner, with
hosted/youtube_connect.py. Nothing here can start one, and no route in the
web version reaches /youtube/connect, /youtube/credentials,
/youtube/settings or /youtube/disconnect (hosted/guard.py keeps them 404).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

CONNECT_FIRST = "Connect YouTube first: the owner runs deploy/youtube-connect.sh on the server."
SIGN_IN_AGAIN = ("Sign in again: the YouTube sign-in expires after 7 days in Testing mode. "
                 "The owner runs deploy/youtube-connect.sh on the server.")
QUOTA_GONE = "Today's 100 YouTube uploads are used up. It resets at midnight Pacific time."
TOO_MANY_UPLOADS = ("That is 10 uploads this hour, the most the web version posts. "
                    "Try again in a little while.")

# app_state flags (not secrets): when the owner signed in, and when that
# sign-in ends (ISO 8601 UTC, "" for no known end).
SIGNED_IN_FLAG = "hosted_youtube_signed_in_at"
EXPIRES_FLAG = "hosted_youtube_sign_in_expires_at"
TESTING_DAYS = 7

# At most this many clips in one owner click.
MAX_ITEMS = 10
# What a visitor sees of GET /youtube/status.
VISITOR_KEYS = ("enabled", "connected")
VISITOR_QUOTA_KEYS = ("remaining", "uploads_limit")


def setup() -> None:
    """At engine startup: the uploader's expired-sign-in words become the web
    version's. Reads and prints nothing secret."""
    from publish import youtube_shorts

    youtube_shorts.EXPIRED_MESSAGE = SIGN_IN_AGAIN


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    # A naive time is the engine's own local time (core/state.py _now).
    return moment if moment.tzinfo else moment.astimezone(timezone.utc)


def record_sign_in(d, *, refresh_expires_in: int | None = None, testing: bool = True,
                   now: datetime | None = None) -> str:
    """Remember when the owner signed in and when it ends. Google's token
    answer gives refresh_token_expires_in for a time-limited sign-in; without
    it, a Testing-mode consent screen means 7 days. Returns the end ("" when
    none is known)."""
    now = now or _now()
    if refresh_expires_in:
        ends = _iso(now + timedelta(seconds=int(refresh_expires_in)))
    elif testing:
        ends = _iso(now + timedelta(days=TESTING_DAYS))
    else:
        ends = ""
    d.set_flag(SIGNED_IN_FLAG, _iso(now))
    d.set_flag(EXPIRES_FLAG, ends)
    return ends


def sign_in_expires_at(d) -> str | None:
    return d.get_flag(EXPIRES_FLAG, "") or None


def _refresh_failed_since_sign_in(d) -> bool:
    """The newest finished publish job (done or failed) failed because the
    sign-in no longer works, and no new sign-in has happened since. A later
    upload that went through clears it, and so does any other failure (a
    network error is not a sign-in failure)."""
    row = d.conn.execute(
        "SELECT status, error, updated_at FROM publish_jobs WHERE status IN ('done', 'failed') "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None or row["status"] != "failed":
        return False
    if not str(row["error"] or "").startswith(SIGN_IN_AGAIN[:14]):
        return False
    signed = _parse(d.get_flag(SIGNED_IN_FLAG, "") or "")
    failed = _parse(str(row["updated_at"] or ""))
    return signed is None or failed is None or failed >= signed


def readiness(d, status: dict, *, now: datetime | None = None) -> tuple[bool, str]:
    """(ready, message) for an owner click, from GET /youtube/status's
    payload. The message is "" when ready."""
    if not status.get("enabled") or not status.get("connected"):
        return False, CONNECT_FIRST
    ends = _parse(sign_in_expires_at(d) or "")
    if ends is not None and (now or _now()) >= ends:
        return False, SIGN_IN_AGAIN
    if _refresh_failed_since_sign_in(d):
        return False, SIGN_IN_AGAIN
    quota = status.get("quota") or {}
    if "remaining" in quota and int(quota.get("remaining") or 0) <= 0:
        return False, QUOTA_GONE
    return True, ""


def current_status(d) -> dict:
    from hosted import RUNTIME
    from server import youtube_service as service

    return service.status_payload(d, RUNTIME.config or {}, RUNTIME.data_dir)


def status_view(d, status: dict, *, owner: bool) -> dict:
    """GET /youtube/status for the page: the owner sees it all plus the
    sign-in's end; a visitor sees whether posting is ready and the quota
    count, never the channel, the accounts, the scopes or the settings."""
    ready, message = readiness(d, status)
    if owner:
        return {**status, "ready": ready, "message": message,
                "sign_in_expires_at": sign_in_expires_at(d)}
    out = {k: status[k] for k in VISITOR_KEYS if k in status}
    quota = status.get("quota")
    if isinstance(quota, dict):
        out["quota"] = {k: quota[k] for k in VISITOR_QUOTA_KEYS if k in quota}
    out["ready"], out["message"] = ready, message
    return out


def last_job(d, clip_id: int) -> dict | None:
    row = d.conn.execute(
        "SELECT status, error, youtube_id, updated_at FROM publish_jobs "
        "WHERE clip_id = ? ORDER BY id DESC LIMIT 1", (int(clip_id),)
    ).fetchone()
    return dict(row) if row else None
