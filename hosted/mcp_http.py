"""/mcp: Clips Kitty's own MCP server over HTTP, for the AI Chat box on the page.

It wraps the existing pure function server.mcp.handle(message) unchanged, in
the 2025-era Streamable HTTP form (one JSON-RPC message per POST; initialize
returns an Mcp-Session-Id; notifications get 202; GET and DELETE get 405). The
v2 TypeScript client first sends a 2026-07-28 `server/discover` probe; with no
session it gets a 400 JSON-RPC error here, which it reads as "an older server"
and falls back to initialize.

What changes from the stdio server, all here:
  - sessions are bound to the visitor that made them, kept in memory for 2 h;
  - Origin must be one of CK_ALLOWED_ORIGINS, else 403 (the spec's MUST);
  - the page sees only OFFERED_TOOLS. HUMAN_ONLY tools answer with this
    module's NEEDS_CLICK (only publish_plan, which the web version offers), any other hidden tool "not part of the web
    demo". The HyperFrames tools (hyperframes_catalog, hyperframes_guide,
    add_animation, remove_animations) are hidden: the animations stay in the
    desktop app. queue_video loses publish_when_done (and branding: the demo
    has none) and takes only the sample or an upload; every tools/call counts
    against the box_message limit.

The tools reach the engine over loopback (server.mcp._request), which adds
the per-boot internal secret and this visitor's id (hosted.context), so the
hosted guard treats each call as this visitor's and still applies its
allow-list.

The route reads the body on the event loop and runs handle() in the
threadpool (run_in_threadpool, as FastAPI does for a plain `def` route), so
the loopback requests its tools make can still be served by the event loop.
"""

from __future__ import annotations

import json
import secrets
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

# Section 3 of the design.
# Posting goes straight to YouTube Shorts with YouTube's own API: the model
# plans with publish_plan, the page shows the card, and only the owner's click
# uploads (publish_plan_execute is HUMAN_ONLY, and its route owner only).
# WoopSocial's tools (woopsocial_status, schedule_clips_plan) are not offered.
OFFERED_TOOLS: frozenset[str] = frozenset({
    "list_videos", "list_clips", "job_status", "queue_status", "queue_video",
    "clip_captions", "set_clip_text", "clip_posts", "youtube_status", "publish_plan",
    "publish_status",
})

SESSION_S = 2 * 3600
MAX_SESSIONS = 5000

NOT_IN_DEMO = "That is not part of the web demo."
# The web version's answer to a HUMAN_ONLY tool. server/agent.NEEDS_CLICK
# names tools the web version does not offer, so it is not used here.
NEEDS_CLICK = ("Not done: posting needs the owner's click on the plan card. Call publish_plan "
               "with the clip ids so the card shows, and tell the person.")
NO_DOWNLOADS = "The web demo can't download videos. Upload a file or use the sample."
NO_BRANDING = "There is no branding in the web demo, so the clips have none."
TOO_MANY = ("That is the most AI Chat can do in an hour in the web demo. "
            "Try again in a little while.")
BAD_ORIGIN = "This page is not allowed to use Clips Kitty Fire Kitty's MCP server."

# Arguments the page's model never sees and never gets to send.
_HIDDEN_ARGS = {
    "queue_video": ("publish_when_done", "watermark", "watermark_profile_id"),
    # Every Short goes up public, right away: no schedule, no other privacy.
    "publish_plan": ("start_at", "every_hours", "privacy"),
}
_SOURCES = ("sample:", "upload:")

# queue_video's words in the web demo. The desktop's (server/mcp.py) talk
# about links and this computer; here the page's model must only ever offer
# the sample or the visitor's own upload.
_HOSTED_TEXT = {
    "queue_video": {
        "title": "Make Shorts from the sample or an upload",
        "description": (
            "Make Shorts from the GTA 6 sample ('sample:<name>') or a gaming video the "
            "visitor uploaded ('upload:<video_id>'). Clips Kitty Fire Kitty finds the moments "
            "worth posting, crops them to vertical with the facecam and game boxes, and "
            "captions them. Returns a job id; a long video takes a while."
        ),
        "url": "'sample:<name>' or 'upload:<video_id>'",
    },
    "youtube_status": {
        "title": "Is YouTube ready for posting",
        "description": (
            "Whether a click can post Shorts straight to the owner's YouTube channel right "
            "now (YouTube's own API, the YouTube Data API v3), and how many uploads are left "
            "today. If not, it says why in plain words."
        ),
    },
    "publish_plan": {
        "title": "Plan posting clips to YouTube Shorts",
        "description": (
            "Plan posting these clips straight to YouTube Shorts through YouTube's own API "
            "(the YouTube Data API v3). Creates nothing: the page shows a plan card with each "
            "title, and only the app owner's click on its button uploads them, public, right "
            "away. Call it whenever the person asks to post, share or upload clips."
        ),
    },
}

YOUTUBE_PLAN_END = (
    "Nothing is uploaded yet. The page now shows this plan as a card: in this web version "
    "only the app's owner can press its button, which posts each one straight to YouTube "
    "Shorts, public. Tell the person that."
)

_clock = time.time  # replaced in tests
_lock = threading.Lock()
_sessions: dict[str, tuple[str, float]] = {}   # session id -> (visitor, expires)


# ---- the tool list ----------------------------------------------------------------


def _schema_without(schema: dict, names: tuple[str, ...]) -> dict:
    props = (schema or {}).get("properties") or {}
    if not any(n in props for n in names):
        return schema
    out = {**schema, "properties": {k: v for k, v in props.items() if k not in names}}
    if isinstance(schema.get("required"), list):
        out["required"] = [r for r in schema["required"] if r not in names]
    return out


def offered_tools() -> list[dict]:
    """The tools/list entries the web demo offers, in the MCP server's order,
    with the arguments the page may not use taken out."""
    from server.mcp import TOOLS

    out = []
    for tool in TOOLS:
        if tool["name"] not in OFFERED_TOOLS:
            continue
        entry = {k: v for k, v in tool.items() if k != "handler"}
        hidden = _HIDDEN_ARGS.get(tool["name"])
        if hidden:
            entry["inputSchema"] = _schema_without(entry.get("inputSchema") or {}, hidden)
        text = _HOSTED_TEXT.get(tool["name"])
        if text:
            entry["title"], entry["description"] = text["title"], text["description"]
            schema = entry.get("inputSchema") or {}
            props = dict(schema.get("properties") or {})
            if "url" in props and "url" in text:
                props["url"] = {**props["url"], "description": text["url"]}
                entry["inputSchema"] = {**schema, "properties": props}
        out.append(entry)
    return out


# ---- one tool call ----------------------------------------------------------------


def _plan(args: dict):
    """The schedule a schedule_clips_plan call describes, as items, for the
    page's plan card: the same call /agent/chat makes (server/api.py)."""
    from server.mcp import _request, _spacing

    try:
        clip_ids = list(args.get("clip_ids") or [])
        if not clip_ids and args.get("video_id"):
            clips = _request("GET", f"/videos/{args['video_id']}/clips") or []
            clip_ids = [c["id"] for c in clips if c.get("path")]
        return _request("POST", "/woopsocial/batch/plan", {
            "clip_ids": clip_ids,
            "platforms": args.get("platforms") or ["youtube"],
            "hashtags": args.get("hashtags") or [],
            **_spacing(args),
            **({"start_at": args["start_at"]} if args.get("start_at") else {}),
        })
    except Exception:
        return None


def _youtube_plan(args: dict):
    """The plan a publish_plan call describes, for the page's plan card: the
    same POST /publish/plan the tool made, through the guard (public, now)."""
    from server.mcp import _request

    try:
        return _request("POST", "/publish/plan", {"clip_ids": list(args.get("clip_ids") or [])})
    except Exception:
        return None


def _youtube_status_text() -> str:
    from server.mcp import _request

    try:
        status = _request("GET", "/youtube/status") or {}
    except Exception as e:
        return f"Could not read whether YouTube is ready: {e}"
    if not status.get("ready"):
        return status.get("message") or "YouTube is not ready for posting yet."
    quota = status.get("quota") or {}
    return (
        "YouTube is ready: the owner's click on a plan card posts straight to YouTube Shorts. "
        f"{quota.get('remaining', '?')} of {quota.get('uploads_limit', '?')} uploads left today."
    )


def _plan_text(text: str) -> str:
    """publish_plan's answer with its last line (which tells the model to
    call publish_plan_execute) replaced by the web version's."""
    marker = "Show this to the person"
    head = text.split(marker, 1)[0].rstrip()
    return "\n\n".join((head, YOUTUBE_PLAN_END)) if marker in text else text


def call_tool(name: str, arguments, visitor: str) -> dict:
    """One tools/call from the page, with the web demo's rules. Returns an MCP
    CallToolResult."""
    from hosted import limits
    from server import agent, mcp

    if name not in OFFERED_TOOLS:
        if name in agent.HUMAN_ONLY:
            return mcp._tool_text(NEEDS_CLICK)
        return mcp._tool_text(NOT_IN_DEMO, is_error=True)
    if not limits.allow("box_message", visitor):
        return mcp._tool_text(TOO_MANY, is_error=True)

    args = dict(arguments) if isinstance(arguments, dict) else {}
    notes: list[str] = []
    if name == "publish_plan":
        # Public, right away: a schedule or another privacy is not sent.
        for hidden in _HIDDEN_ARGS["publish_plan"]:
            args.pop(hidden, None)
    if name == "youtube_status":
        return mcp._tool_text(_youtube_status_text())
    if name == "queue_video":
        if not str(args.get("url") or "").startswith(_SOURCES):
            return mcp._tool_text(NO_DOWNLOADS, is_error=True)
        branding = [args.pop(k, None) for k in ("watermark", "watermark_profile_id")]
        if any(branding):
            notes.append(NO_BRANDING)

    result: dict = {}

    def run(tool: str, tool_args: dict):
        result.update(mcp._call_tool({"name": tool, "arguments": tool_args}))
        return (result.get("content") or [{}])[0].get("text", ""), None

    # The box's own rule: HUMAN_ONLY refused, publish_when_done dropped and
    # the model told that posting takes a click.
    text, _ = agent.guarded_call(name, args, run)
    text = text.replace(agent.NEEDS_CLICK, NEEDS_CLICK)
    out = dict(result) if result else mcp._tool_text(text)
    if notes or text != (out.get("content") or [{}])[0].get("text"):
        out["content"] = [{"type": "text", "text": "\n".join([text, *notes])}]
    if name == "schedule_clips_plan" and not out.get("isError"):
        plan = _plan(args)
        if isinstance(plan, dict):
            out["structuredContent"] = plan
    if name == "publish_plan" and not out.get("isError"):
        text = (out.get("content") or [{}])[0].get("text", "")
        out["content"] = [{"type": "text", "text": _plan_text(text)}]
        plan = _youtube_plan(args)
        if isinstance(plan, dict) and plan.get("items"):
            out["structuredContent"] = plan
    return out


# ---- sessions ---------------------------------------------------------------------


def _new_session(visitor: str) -> str:
    sid = secrets.token_urlsafe(24)
    now = _clock()
    with _lock:
        for old in [k for k, (_, exp) in _sessions.items() if exp <= now]:
            _sessions.pop(old, None)
        while len(_sessions) >= MAX_SESSIONS:
            _sessions.pop(next(iter(_sessions)))
        _sessions[sid] = (visitor, now + SESSION_S)
    return sid


def _session_ok(sid: str, visitor: str) -> bool:
    with _lock:
        held = _sessions.get(sid)
        if held is None:
            return False
        if held[1] <= _clock():
            _sessions.pop(sid, None)
            return False
        return held[0] == visitor


# ---- the route --------------------------------------------------------------------

router = APIRouter()


def _rpc_error(status: int, msg_id, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}},
                        status_code=status)


def origin_ok(origin: str | None) -> bool:
    from hosted import allowed_origins

    return bool(origin) and origin.rstrip("/") in allowed_origins()


def respond(raw: bytes, origin: str | None, session_id: str | None, visitor: str | None) -> Response:
    """The whole of one POST /mcp, run in the threadpool."""
    from server import mcp

    if not origin_ok(origin):
        return JSONResponse({"detail": BAD_ORIGIN}, status_code=403)
    if not visitor:
        return JSONResponse({"detail": "No visitor id."}, status_code=400)
    try:
        message = json.loads(raw or b"")
    except ValueError:
        return _rpc_error(400, None, mcp.PARSE_ERROR, "invalid JSON")
    if not isinstance(message, dict):
        # JSON-RPC batches went with the 2025-06-18 revision.
        return _rpc_error(400, None, mcp.INVALID_REQUEST, "one JSON-RPC message per request")

    method = message.get("method")
    msg_id = message.get("id")
    if method == "initialize" and msg_id is not None:
        answer = mcp.handle(message)
        sid = _new_session(visitor)
        return JSONResponse(answer, headers={"Mcp-Session-Id": sid})

    if msg_id is None and method is not None:
        return Response(status_code=202)  # a notification, never answered
    if not session_id:
        # The v2 client's 2026-07-28 probe lands here, and falls back to initialize.
        return _rpc_error(400, msg_id, mcp.INVALID_REQUEST, "No session: send initialize first.")
    if not _session_ok(session_id, visitor):
        return _rpc_error(404, msg_id, mcp.INVALID_REQUEST, "That session has expired. Start a new chat.")

    if method == "tools/list":
        return JSONResponse(mcp._result(msg_id, {"tools": offered_tools()}))
    if method == "tools/call":
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return JSONResponse(mcp._error(msg_id, mcp.INVALID_PARAMS, "params must be an object"))
        result = call_tool(str(params.get("name") or ""), params.get("arguments"), visitor)
        return JSONResponse(mcp._result(msg_id, result))
    answer = mcp.handle(message)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(answer)


@router.post("/mcp")
async def mcp_post(request: Request):
    from hosted import context, visitors

    raw = await request.body()
    # The tools' loopback calls carry this address, so a run queued from
    # AI Chat counts against the same per-IP limit as one from the page.
    with context.use_ip(visitors.client_ip(request.scope)):
        return await run_in_threadpool(
            respond, raw, request.headers.get("origin"), request.headers.get("mcp-session-id"),
            context.current(),
        )


@router.get("/mcp")
async def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete():
    return Response(status_code=405, headers={"Allow": "POST"})


def start(app, *, config, db, worker, data_dir) -> None:
    """Nothing to start: sessions live in memory. Kept for install()'s contract."""


def reset() -> None:
    """Forget every session (tests)."""
    with _lock:
        _sessions.clear()
