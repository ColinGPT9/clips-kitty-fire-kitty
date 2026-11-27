"""Auto-delete after 24 h (design section 4, M9).

A thread wakes every 30 minutes. For each hosted_owners row older than 24 h
that is not the public example:
  1. the app's own DELETE /videos/{id} route body removes the download, the
     transcript (<data>/transcripts/<id>.json: it lists that folder and
     unlinks <id>.json, so a sample's copied transcript goes too), the voice
     profile, the clip folder and the video's rows. It is called as it is,
     not copied, so its logic is unchanged;
  2. the transcript is checked once more and removed if anything left it;
  3. the video's job rows and ownership rows go;
  4. the visitor's upload folder <data>/hosted/<visitor> goes once they own
     nothing else.
A video that is processing right now (the route says 409) waits for the next
round. Prompts, media tokens and owner tokens live only in memory.

Settings (environment): CK_KEEP_HOURS (24), CK_CLEANUP_EVERY_S (1800).
"""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from hosted import visitors

_stop = threading.Event()
_thread: threading.Thread | None = None


def keep_seconds() -> float:
    try:
        return float(os.environ.get("CK_KEEP_HOURS", "") or 24) * 3600
    except ValueError:
        return 24 * 3600.0


def every_seconds() -> float:
    try:
        return float(os.environ.get("CK_CLEANUP_EVERY_S", "") or 1800)
    except ValueError:
        return 1800.0


def _delete_route(app):
    for route in getattr(app, "routes", []):
        if getattr(route, "path", None) == "/videos/{video_id}" and "DELETE" in (getattr(route, "methods", None) or ()):
            return route.endpoint
    raise RuntimeError("the app has no DELETE /videos/{video_id} route")


def run_once(app, *, db, data_dir) -> list[str]:
    """One pass. Returns the video ids it deleted."""
    from fastapi import HTTPException

    from core.paths import safe_name

    data_dir = Path(data_dir)
    delete_video = _delete_route(app)
    d = db()
    try:
        rows = visitors.expired(d, keep_seconds())
    finally:
        d.close()

    deleted: list[str] = []
    for visitor, vid in rows:
        if vid:
            if safe_name(vid) is None:
                continue
            try:
                delete_video(vid)
            except HTTPException as e:
                if e.status_code == 409:
                    continue  # processing right now: next round
                if e.status_code != 404:
                    print(f"Clips Kitty Fire Kitty clean-up: could not delete {vid} ({e.status_code})")
                    continue
            transcript = data_dir / "transcripts" / f"{vid}.json"
            transcript.unlink(missing_ok=True)
            d = db()
            try:
                visitors.forget_jobs_of(d, vid)
                visitors.forget(d, vid)
            finally:
                d.close()
            deleted.append(vid)
        d = db()
        try:
            left = visitors.visitor_videos(d, visitor)
        finally:
            d.close()
        if not left and visitors.VISITOR_RE.match(visitor or ""):
            shutil.rmtree(data_dir / "hosted" / visitor, ignore_errors=True)
    return deleted


def _loop(app, db, data_dir) -> None:
    while not _stop.wait(every_seconds()):
        try:
            gone = run_once(app, db=db, data_dir=data_dir)
            if gone:
                print(f"Clips Kitty Fire Kitty clean-up: deleted {len(gone)} video(s) older than a day.")
        except Exception as e:  # housekeeping must never take the engine down
            print(f"Clips Kitty Fire Kitty clean-up failed: {e.__class__.__name__}")


def start(app, *, db, data_dir) -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(app, db, data_dir), daemon=True, name="hosted-cleanup")
    _thread.start()


def stop() -> None:
    _stop.set()
