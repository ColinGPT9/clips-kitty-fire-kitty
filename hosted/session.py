"""GET /hosted/session and GET /hosted/agent-brief (design sections 3 and 4).

/hosted/session is what the page polls every 3 s: the visitor's id, their
job's place in line, the limits, owner yes or no, the source link (AGPL
section 13), the samples, the public example, and a fresh media token. For
the owner only, also the live llm.backend (acceptance check 2).

/hosted/agent-brief is the AI Chat panel's system text and tool list, made in
Python so there is one copy: server/agent.py SYSTEM, the time line, and the
web demo's own note, plus the tools hosted/mcp_http.py offers.
"""

from __future__ import annotations

import os
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from hosted import RUNTIME, limits, owner, visitors

router = APIRouter()

HOSTED_NOTE = (
    "This is Clips Kitty Fire Kitty, the web version of Clips Kitty (built on Clips Kitty for #BuildHybridAI). Videos come from the sample or an upload: "
    "pass url 'sample:<name>' or 'upload:<video_id>' to queue_video. Do not pass branding; "
    "there is no branding in the web demo. The web demo has no animations (they are in the "
    "Clips Kitty desktop app). Posting goes straight to YouTube Shorts through YouTube's own "
    "API (the YouTube Data API v3): call publish_plan with the clip ids; the page shows the plan "
    "card, and only the app owner's click on it uploads each one, public. You never upload. "
    "The web version makes gaming Shorts only. Runs you queue have no layout boxes: for their own "
    "video, people upload it on the page, or attach it to their AI Chat message with the paperclip, "
    "and place the boxes in the picker the page shows."
)

SECONDS_PER_RUN_GUESS = 300


def source_url() -> str:
    return os.environ.get("CK_SOURCE_URL", "").strip() or "https://github.com/ColinGPT9/clips-kitty-fire-kitty"


def _place(d, job_id: int | None) -> dict:
    if job_id is None:
        return {"job_id": None, "status": None, "position": None, "minutes": None}
    from core import queue

    row = d.get_job(job_id)
    status = row["status"] if row else None
    if status == "running":
        return {"job_id": job_id, "status": status, "position": 0, "minutes": None}
    ahead = queue.waiting_ahead(d, job_id)
    running = d.conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status = 'running' AND type = 'process'"
    ).fetchone()[0]
    # Before this server has finished a run, the queue's own guess is an hour
    # a video (a desktop's long VOD); a demo run is minutes.
    est = queue.estimate(d)
    per = (est.get("per_video_seconds") if est.get("samples") else 0) or SECONDS_PER_RUN_GUESS
    position = ahead + 1
    return {
        "job_id": job_id,
        "status": status,
        "position": position,
        "minutes": max(1, round((ahead + running) * per / 60)),
    }


def limits_payload() -> dict:
    return {
        "upload_max_mb": limits.upload_max_bytes() // (1024 * 1024),
        "upload_max_minutes": limits.upload_max_seconds() // 60,
        "uploads_per_day_per_ip": limits.limit("upload_ip")[0],
        "runs_per_day": limits.limit("run_visitor")[0],
        "box_messages_per_hour": limits.limit("box_message")[0],
    }


@router.get("/hosted/session")
def session(request: Request):
    from hosted import inputs

    visitor = request.scope.get("ck_visitor")
    if not visitor:
        raise HTTPException(400, "Reload the page and try again.")
    is_owner = owner.request_is_owner(request)
    d = RUNTIME.db()
    try:
        place = _place(d, visitors.active_job(d, visitor))
        videos = visitors.visitor_videos(d, visitor)
    finally:
        d.close()
    body = {
        "visitor": visitor,
        "owner": is_owner,
        "queue": place,
        "videos": videos,
        "limits": limits_payload(),
        "source_url": source_url(),
        "samples": inputs.public_samples(),
        "public_video_ids": sorted(visitors.public_ids()),
        "media_token": visitors.media_token(visitor),
    }
    if is_owner:
        body["llm_backend"] = str((RUNTIME.config or {}).get("llm", {}).get("backend") or "")
    return body


def offered_tools() -> list[dict]:
    try:
        from hosted import mcp_http
    except ModuleNotFoundError as e:
        if e.name != "hosted.mcp_http":
            raise
        return []
    return list(mcp_http.offered_tools())


def brief_system() -> str:
    from server.agent import SYSTEM

    now = datetime.now().astimezone()
    when = (
        f"The time right now is {now.isoformat(timespec='seconds')}. "
        "Work out any 'tomorrow' or 'tonight' from that, and always pass times "
        "in RFC 3339 WITH the offset, like 2026-09-18T12:00:00-05:00."
    )
    return "\n".join((SYSTEM, when, HOSTED_NOTE))


@router.get("/hosted/agent-brief")
def agent_brief():
    return {"system": brief_system(), "tools": offered_tools()}
