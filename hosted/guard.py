"""The hosted guard: an allow-list in front of the whole engine (section 4).

Anything not on the list is 404 "Not part of the web demo." Rows that touch a
video, a job or a clip check that it is the calling visitor's own (or, for a
GET, the public example's). List routes are filtered here, in the response.

The table, as the design has it (eng:bridge's routes check their own prompt
ownership; this layer lets them through with a visitor):

    GET  /hosted/session, /hosted/agent-brief          anyone
    PUT  /hosted/upload, POST /hosted/run, /hosted/owner anyone (limits in the routes)
    GET  /hosted/prompts/next, POST /hosted/prompts/{id}/answer|fail   a visitor
    POST|GET|DELETE /mcp                               anyone (mcp_http: 405, Origin, tools)
    POST /jobs                                         loopback MCP only, sample:/upload:
                                                       rerouted to /hosted/run; else 403
    GET  /jobs, /queue, /videos                        filtered to own (and public) rows
    GET  /jobs/{id}, POST /jobs/{id}/retry, DELETE /jobs/{id}, POST /cancel   own
    GET  /videos/{id}/clips (also public), DELETE /videos/{id}   own
    PATCH|DELETE /clips/{id}                           own
    GET  /clips/{id}/captions|words|posts              own or public
    GET  /clips/{id}/publish                           own or public; + last_job; the
                                                       channel and the request owner only
    GET  /media/{id}, /media/preview/{id}              media token, own or public;
                                                       &download=1 adds Content-Disposition
    GET  /woopsocial/status, POST /woopsocial/batch/plan  anyone, own (or public) clips
    POST /woopsocial/batch                             owner token only, else 403
    GET  /youtube/status                               anyone; + ready, message; the
                                                       channel and settings owner only
    POST /publish/plan                                 anyone (30 an hour), own (or public)
                                                       clips, public now, nothing created
    POST /publish/plan/execute                         owner token only, else 403; own (or
                                                       public) clips, public now, 10 an hour
    GET  /youtube/uploads                              owner token only, else 403
    /ws                                                closed
    everything else                                    404

Posting goes straight to YouTube Shorts with YouTube's own API (the YouTube
Data API v3, hosted/youtube.py): only the owner's click on the plan card
uploads. /youtube/connect, /youtube/credentials, /youtube/settings and
/youtube/disconnect are not on the list: the owner signs in on the server
with deploy/youtube-connect.sh.

The HyperFrames animation routes (/animations/*, /clips/{id}/animations and
the re-render that adds or removes one, /clips/{id}/render) are not on the
list: the web demo does not offer animations; they stay in the desktop app.
"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs

from hosted import RUNTIME, limits, owner, visitors

NOT_HERE = "Not part of the web demo."
OWNER_ONLY = ("Posting is on only for the app's owner in this demo. "
              "In the desktop app this button posts to your accounts.")
BODY_MAX = 1024 * 1024
# Every other request's body (POST /mcp, /hosted/run, /hosted/owner, a prompt's
# answer): read here with this cap, so none can fill the engine's memory. Only
# PUT /hosted/upload streams a big body, and checks its own size.
ANY_BODY_MAX = 4 * 1024 * 1024
STREAMED = {("PUT", "/hosted/upload")}
# What a visitor never sees of a job: the server's file paths and the raw
# request the job was made from.
JOB_PRIVATE = ("log_path", "payload")
# What only the owner sees of the WoopSocial status.
WOOP_PRIVATE = ("key_tail", "project_id", "storage")

class Deny(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Plan:
    """What the guard does with an allowed request."""

    def __init__(self):
        self.body = None            # callable(dict) -> dict: rewrite the JSON body
        self.response = None        # callable(status, data) -> data: rewrite the JSON answer
        self.headers: list = []     # extra response headers
        self.path: str | None = None  # route the request elsewhere
        self.slot = False           # hold limits.render_slot() while it runs


# ---- the rules -------------------------------------------------------------------

_RULES: list[tuple[str, re.Pattern, object]] = []


def rule(methods: str, pattern: str):
    def register(fn):
        for method in methods.split("|"):
            _RULES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return register


def _anyone(ctx, m, plan):
    return None


for _path in ("/hosted/session", "/hosted/agent-brief"):
    rule("GET", _path)(_anyone)


@rule("GET", "/woopsocial/status")
def _woop_status(ctx, m, plan):
    if ctx["owner"]:
        return

    def hide(status, data):
        if status == 200 and isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in WOOP_PRIVATE}
        return data
    plan.response = hide
rule("PUT", "/hosted/upload")(_anyone)
rule("POST", "/hosted/run")(_anyone)
rule("POST", "/hosted/owner")(_anyone)
rule("POST|GET|DELETE", "/mcp")(_anyone)


def _need_visitor(ctx):
    if not ctx["visitor"]:
        raise Deny(404, NOT_HERE)


@rule("GET", "/hosted/prompts/next")
@rule("POST", r"/hosted/prompts/[A-Za-z0-9_-]{1,64}/(?:answer|fail)")
def _prompts(ctx, m, plan):
    _need_visitor(ctx)


def _with_db(fn):
    d = RUNTIME.db()
    try:
        return fn(d)
    finally:
        d.close()


def _own_clip(ctx, clip_id: int) -> None:
    if not _with_db(lambda d: visitors.owns_clip(d, ctx["visitor"], clip_id)):
        raise Deny(404, NOT_HERE)


def _see_clip(ctx, clip_id: int) -> None:
    if not _with_db(lambda d: visitors.can_see_clip(d, ctx["visitor"], clip_id)):
        raise Deny(404, NOT_HERE)


def _with_note(d, row: dict) -> dict:
    for key in JOB_PRIVATE:
        row.pop(key, None)
    if row.get("status") == "cancelled":
        note = visitors.note_for(d, str(row.get("video_id") or ""))
        if note:
            row["error"] = note
    return row


@rule("POST", "/jobs")
def _post_jobs(ctx, m, plan):
    # Only the MCP queue_video tool, over loopback with the internal secret,
    # and only for the sample or an upload. Everything else would download.
    if not ctx["internal"]:
        raise Deny(403, "The web demo can't download videos. Upload a file or use the sample.")
    from hosted.inputs import NO_DOWNLOADS, options_from_job_body

    def rewrite(body: dict) -> dict:
        url = str(body.get("url") or "")
        if not (url.startswith("sample:") or url.startswith("upload:")):
            raise Deny(403, NO_DOWNLOADS)
        return {"source": url, "options": options_from_job_body(body)}

    plan.body = rewrite
    plan.path = "/hosted/run"


@rule("GET", "/jobs")
def _list_jobs(ctx, m, plan):
    def keep(status, data):
        if status != 200 or not isinstance(data, list):
            return data
        return _with_db(lambda d: [_with_note(d, r) for r in data
                                   if isinstance(r, dict) and visitors.owns_job(d, ctx["visitor"], int(r.get("id") or 0))])
    plan.response = keep


@rule("GET", "/queue")
def _queue(ctx, m, plan):
    def keep(status, data):
        if status != 200 or not isinstance(data, dict):
            return data

        def run(d):
            out = dict(data)
            for key in ("processing", "queued", "completed", "failed"):
                rows = data.get(key)
                if isinstance(rows, list):
                    out[key] = [_with_note(d, r) for r in rows
                                if isinstance(r, dict) and visitors.owns_job(d, ctx["visitor"], int(r.get("id") or 0))]
            return out
        return _with_db(run)
    plan.response = keep


@rule("GET", "/videos")
def _videos(ctx, m, plan):
    def keep(status, data):
        if status != 200 or not isinstance(data, list):
            return data
        return _with_db(lambda d: [r for r in data if isinstance(r, dict)
                                   and visitors.can_see_video(d, ctx["visitor"], str(r.get("video_id") or ""))])
    plan.response = keep


@rule("GET", r"/jobs/(\d+)")
def _get_job(ctx, m, plan):
    job_id = int(m.group(1))
    if not _with_db(lambda d: visitors.owns_job(d, ctx["visitor"], job_id)):
        raise Deny(404, NOT_HERE)

    def note(status, data):
        if status == 200 and isinstance(data, dict):
            data = _with_db(lambda d: _with_note(d, data))
            # The page's progress bar: where a running job is (stage, label,
            # percent, eta_seconds), since the hosted page has no event stream.
            if data.get("status") == "running" and RUNTIME.worker is not None:
                data["progress"] = RUNTIME.worker.progress_snapshot(job_id)
        return data
    plan.response = note


@rule("POST", r"/jobs/(\d+)/retry")
def _retry(ctx, m, plan):
    from hosted.inputs import BUSY

    job_id = int(m.group(1))
    visitor = ctx["visitor"]

    def check(d):
        if not visitors.owns_job(d, visitor, job_id):
            raise Deny(404, NOT_HERE)
        active = visitors.active_job(d, visitor)
        if active is not None and active != job_id:
            raise Deny(409, "You already have a video in line. Wait for it to finish first.")
        row = d.get_job(job_id)
        kind = row["type"] if row else ""
        if kind == "process":
            waiting = d.conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status = 'queued' AND type = 'process'"
            ).fetchone()[0]
            if waiting >= limits.max_waiting():
                raise Deny(503, BUSY)
        return kind
    # A retried run is a run: the same limits as POST /hosted/run, counted
    # only when the retry is taken.
    charge = _with_db(check) == "process" and not ctx["owner"]
    ip = visitors.client_ip(ctx["scope"])
    if charge:
        if not limits.peek("run_visitor", visitor):
            raise Deny(429, "That is all the runs for today on this page. Open the finished example.")
        if not limits.peek("run_ip", ip):
            raise Deny(429, "That is all the runs for today from this network. Open the finished example.")

    def clear_note(status, data):
        # A retried run is a fresh start: the old "page was closed" note goes.
        if status == 200:
            if charge:
                limits.hit("run_visitor", visitor)
                limits.hit("run_ip", ip)
            _with_db(lambda d: visitors.set_note(d, visitors.job_video(d, job_id) or "", ""))
        return data
    plan.response = clear_note


@rule("DELETE", r"/jobs/(\d+)")
def _delete_job(ctx, m, plan):
    job_id = int(m.group(1))
    if not _with_db(lambda d: visitors.owns_job(d, ctx["visitor"], job_id)):
        raise Deny(404, NOT_HERE)


@rule("POST", "/cancel")
def _cancel(ctx, m, plan):
    def check(body: dict) -> dict:
        vid = str(body.get("video_id") or "")
        if not vid:
            url = str(body.get("url") or "")
            vid = url.split(":", 1)[1] if url.startswith("local:") else ""
        if not vid or not _with_db(lambda d: visitors.owns_video(d, ctx["visitor"], vid)):
            raise Deny(404, NOT_HERE)
        return {"video_id": vid}
    plan.body = check


@rule("GET", r"/videos/([^/]+)/clips")
def _video_clips(ctx, m, plan):
    vid = m.group(1)
    if not _with_db(lambda d: visitors.can_see_video(d, ctx["visitor"], vid)):
        raise Deny(404, NOT_HERE)


@rule("DELETE", r"/videos/([^/]+)")
def _delete_video(ctx, m, plan):
    vid = m.group(1)
    if not _with_db(lambda d: visitors.owns_video(d, ctx["visitor"], vid)):
        raise Deny(404, NOT_HERE)

    def forget(status, data):
        if status == 200:
            def run(d):
                visitors.forget_jobs_of(d, vid)
                visitors.forget(d, vid)
            _with_db(run)
        return data
    plan.response = forget


@rule("PATCH|DELETE", r"/clips/(\d+)")
def _own_clip_rule(ctx, m, plan):
    _own_clip(ctx, int(m.group(1)))


@rule("GET", r"/clips/(\d+)/(?:captions|words|posts)")
def _see_clip_rule(ctx, m, plan):
    _see_clip(ctx, int(m.group(1)))


@rule("GET", r"/media/(?:preview/)?(\d+)")
def _media(ctx, m, plan):
    clip_id = int(m.group(1))
    # The visitor here comes from the media token (App Check layer).
    _see_clip(ctx, clip_id)
    query = parse_qs((ctx["scope"].get("query_string") or b"").decode("latin-1"))
    if (query.get("download") or [""])[0] == "1":
        plan.headers.append(
            (b"content-disposition", f'attachment; filename="clips-kitty-fire-kitty-clip-{clip_id}.mp4"'.encode())
        )


def _clips_visible(ctx, body: dict) -> None:
    ids = body.get("clip_ids") or []
    if not isinstance(ids, list):
        raise Deny(400, "No clips were chosen.")
    for clip_id in ids:
        try:
            cid = int(clip_id)
        except (TypeError, ValueError):
            raise Deny(404, NOT_HERE) from None
        _see_clip(ctx, cid)


@rule("POST", "/woopsocial/batch/plan")
def _plan(ctx, m, plan):
    def check(body: dict) -> dict:
        _clips_visible(ctx, body)
        return {**body, "platforms": ["youtube"], "discord_destination_id": None}
    plan.body = check


@rule("POST", "/woopsocial/batch")
def _batch(ctx, m, plan):
    if not ctx["owner"]:
        raise Deny(403, OWNER_ONLY)

    def check(body: dict) -> dict:
        _clips_visible(ctx, body)
        return {**body, "platforms": ["youtube"], "discord_destination_id": None}
    plan.body = check


# ---- straight to YouTube Shorts (hosted/youtube.py) -----------------------------

# What a visitor never sees of a clip's upload: which channel, and the raw
# request the job was made from.
UPLOAD_PRIVATE = ("channel_id", "channel_title")
PUBLISH_JOB_PRIVATE = ("request",)
PLAN_MAX = 50


def _youtube_ready(ctx) -> dict:
    from hosted import youtube

    def run(d):
        status = youtube.current_status(d)
        return status, youtube.readiness(d, status)
    status, (ready, message) = _with_db(run)
    if not ready:
        from hosted.youtube import QUOTA_GONE
        raise Deny(429 if message == QUOTA_GONE else 409, message)
    return status


def _youtube_enabled() -> bool:
    """YouTube posting is switched on. When it is off the plan route itself
    answers 404, so a visitor's preview keeps the plain 409 words instead."""
    from server import youtube_service as service

    return bool(_with_db(service.is_enabled))


def _clip_ids(raw, cap: int) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise Deny(400, "No clips were chosen.")
    out: list[int] = []
    for value in raw:
        try:
            cid = int(value)
        except (TypeError, ValueError):
            raise Deny(404, NOT_HERE) from None
        if cid not in out:
            out.append(cid)
    if len(out) > cap:
        raise Deny(400, f"Choose at most {cap} clips at a time.")
    return out


@rule("GET", "/youtube/status")
def _yt_status(ctx, m, plan):
    from hosted import youtube

    def view(status, data):
        if status == 200 and isinstance(data, dict):
            return _with_db(lambda d: youtube.status_view(d, data, owner=ctx["owner"]))
        return data
    plan.response = view


@rule("POST", "/publish/plan")
def _yt_plan(ctx, m, plan):
    # A preview: it creates nothing, but each one reads the database.
    if not ctx["internal"] and not ctx["owner"] and not limits.allow("publish_plan", ctx["visitor"] or ""):
        raise Deny(429, "That is a lot of plans in an hour. Try again in a little while.")

    def check(body: dict) -> dict:
        ids = _clip_ids(body.get("clip_ids"), PLAN_MAX)
        for cid in ids:
            _see_clip(ctx, cid)
        try:
            _youtube_ready(ctx)
        except Deny as e:
            # A used-up quota still plans: the route itself says so in a warning.
            # A visitor's preview also goes through on any other not-ready
            # reason (an expired sign-in after 7 days, say), so the card still
            # shows; only the owner's execute stays strict.
            if e.status != 429 and (ctx["owner"] or not _youtube_enabled()):
                raise
        return {"clip_ids": ids, "privacy": "public"}
    plan.body = check


@rule("POST", "/publish/plan/execute")
def _yt_execute(ctx, m, plan):
    from hosted import youtube

    if not ctx["owner"]:
        raise Deny(403, OWNER_ONLY)

    def check(body: dict) -> dict:
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise Deny(400, "The plan is empty.")
        titles: dict[int, str] = {}
        raw_ids = []
        for item in items:
            if not isinstance(item, dict):
                raise Deny(400, "That request could not be read.")
            raw_ids.append(item.get("clip_id"))
            try:
                cid = int(item.get("clip_id"))
            except (TypeError, ValueError):
                raise Deny(404, NOT_HERE) from None
            title = item.get("title")
            if isinstance(title, str) and title.strip():
                titles[cid] = title.strip()[:100]
        ids = _clip_ids(raw_ids, youtube.MAX_ITEMS)
        for cid in ids:
            _see_clip(ctx, cid)
        _youtube_ready(ctx)
        # Counted before the uploads start, under one lock, so two requests
        # at once cannot both pass with 10.
        if not limits.take("owner_upload", "owner", len(ids)):
            raise Deny(429, youtube.TOO_MANY_UPLOADS)
        # Public, now: no schedule, nothing else the page sent.
        return {"items": [{"clip_id": cid, "title": titles.get(cid), "privacy": "public",
                           "publish_at": None} for cid in ids]}
    plan.body = check


@rule("GET", "/youtube/uploads")
def _yt_uploads(ctx, m, plan):
    if not ctx["owner"]:
        raise Deny(403, OWNER_ONLY)


@rule("GET", r"/clips/(\d+)/publish")
def _yt_clip_publish(ctx, m, plan):
    from hosted import youtube

    clip_id = int(m.group(1))
    _see_clip(ctx, clip_id)

    def view(status, data):
        if status != 200 or not isinstance(data, dict):
            return data
        out = dict(data)
        out["last_job"] = _with_db(lambda d: youtube.last_job(d, clip_id))
        if not ctx["owner"]:
            if isinstance(out.get("upload"), dict):
                out["upload"] = {k: v for k, v in out["upload"].items() if k not in UPLOAD_PRIVATE}
            if isinstance(out.get("job"), dict):
                out["job"] = {k: v for k, v in out["job"].items() if k not in PUBLISH_JOB_PRIVATE}
        return out
    plan.response = view


def decide(scope) -> Plan:
    method, path = scope.get("method"), scope.get("path") or ""
    ctx = {
        "scope": scope,
        "visitor": scope.get("ck_visitor"),
        "internal": bool(scope.get("ck_internal")),
        "owner": owner.scope_is_owner(scope),
    }
    for want, pattern, fn in _RULES:
        if want != method:
            continue
        m = pattern.match(path)
        if m:
            plan = Plan()
            fn(ctx, m, plan)
            return plan
    raise Deny(404, NOT_HERE)


# ---- the ASGI layer ---------------------------------------------------------------


async def _read_body(receive, cap: int = BODY_MAX) -> bytes:
    chunks, size = [], 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise Deny(400, "The request was cut off.")
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > cap:
            raise Deny(413, "That request is too big.")
        chunks.append(chunk)
        if not message.get("more_body"):
            return b"".join(chunks)


async def _capped(receive, scope):
    """The whole body, read here under ANY_BODY_MAX, and a receive that
    hands it on. A Content-Length over the cap is refused before reading."""
    for key, value in scope.get("headers") or []:
        if key.lower() == b"content-length":
            try:
                if int(value) > ANY_BODY_MAX:
                    raise Deny(413, "That request is too big.")
            except ValueError:
                raise Deny(400, "That request could not be read.") from None
    raw = await _read_body(receive, ANY_BODY_MAX)
    sent = False

    async def replay():
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": raw, "more_body": False}
    return replay, scope


def _set_header(headers: list, name: bytes, value: bytes) -> list:
    return [(k, v) for k, v in headers if k.lower() != name] + [(name, value)]


class GuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            # /ws broadcasts every job's progress to whoever listens. The page
            # polls /hosted/session and /jobs/{id} instead.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope.get("method") == "OPTIONS":
            # A preflight the CORS layer did not answer (no Origin): nothing here.
            return await visitors.send_json(send, 404, {"detail": NOT_HERE})
        try:
            plan = decide(scope)
            method = scope.get("method")
            if plan.body is None and method in ("POST", "PUT", "PATCH", "DELETE") \
                    and (method, scope.get("path")) not in STREAMED:
                receive, scope = await _capped(receive, scope)
            if plan.body is not None:
                raw = await _read_body(receive)
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    raise Deny(400, "That request could not be read.") from None
                if not isinstance(body, dict):
                    raise Deny(400, "That request could not be read.")
                new = json.dumps(plan.body(body)).encode()
                sent = False

                async def receive_new():
                    nonlocal sent
                    if sent:
                        return {"type": "http.disconnect"}
                    sent = True
                    return {"type": "http.request", "body": new, "more_body": False}

                receive = receive_new
                scope = dict(scope)
                scope["headers"] = _set_header(
                    _set_header(list(scope.get("headers") or []), b"content-length", str(len(new)).encode()),
                    b"content-type", b"application/json",
                )
        except Deny as e:
            return await visitors.send_json(send, e.status, {"detail": e.detail})

        if plan.path is not None:
            scope = dict(scope)
            scope["path"] = plan.path
            scope["raw_path"] = plan.path.encode()

        if plan.response is not None:
            send = _buffered(send, plan.response)
        elif plan.headers:
            send = _with_headers(send, plan.headers)

        if plan.slot:
            try:
                with limits.render_slot():
                    await self.app(scope, receive, send)
            except limits.Busy as e:
                return await visitors.send_json(send, 429, {"detail": str(e)})
            return
        await self.app(scope, receive, send)


def _with_headers(send, extra: list):
    async def wrapped(message):
        if message["type"] == "http.response.start":
            headers = list(message.get("headers") or [])
            for name, value in extra:
                headers = _set_header(headers, name, value)
            message = {**message, "headers": headers}
        await send(message)
    return wrapped


def _buffered(send, transform):
    """Holds a JSON answer until it is complete, rewrites it, then sends it."""
    state = {"start": None, "chunks": []}

    async def wrapped(message):
        if message["type"] == "http.response.start":
            state["start"] = message
            return
        if message["type"] != "http.response.body":
            await send(message)
            return
        state["chunks"].append(message.get("body", b""))
        if message.get("more_body"):
            return
        start = state["start"]
        raw = b"".join(state["chunks"])
        status = int(start.get("status") or 200)
        headers = list(start.get("headers") or [])
        is_json = any(k.lower() == b"content-type" and b"json" in v for k, v in headers)
        if is_json:
            try:
                data = json.loads(raw or b"null")
                raw = json.dumps(transform(status, data)).encode()
            except ValueError:
                pass
        headers = _set_header(headers, b"content-length", str(len(raw)).encode())
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": raw})

    return wrapped
