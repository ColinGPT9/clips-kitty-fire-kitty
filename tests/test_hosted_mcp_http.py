"""hosted/mcp_http.py: Clips Kitty's MCP server over HTTP for Clips Kitty Fire Kitty's AI Chat.

initialize and its session header, 202 for a notification, 405 for GET and
DELETE, 403 for a bad Origin, sessions bound to their visitor, the v2
client's probe falling back, the offered tools only, HUMAN_ONLY refused,
publish_when_done dropped, the HyperFrames tools hidden, the box_message limit, the plan's
structured items, and the loopback headers reaching each tool's request."""

import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from hosted import context, limits, mcp_http
from server import agent, mcp

A = "a" * 32
B = "b" * 32
ORIGIN = "https://clips-kitty-fire-kitty.web.app"


class _Visitor:
    """Stand-in for eng:gate's VisitorMiddleware (pure ASGI)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        visitor = None
        for name, value in scope.get("headers") or []:
            if name == b"x-ck-visitor":
                visitor = value.decode()
        with context.use(visitor):
            await self.app(scope, receive, send)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("CK_ALLOWED_ORIGINS", f"{ORIGIN},https://clips-kitty-fire-kitty.firebaseapp.com")
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.delenv("CLIPS_STUDIO_API", raising=False)
    mcp_http.reset()
    limits.reset()
    yield
    mcp_http.reset()
    limits.reset()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(mcp_http.router)
    app.add_middleware(_Visitor)
    mcp_http.start(app, config={}, db=None, worker=None, data_dir=".")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def engine(monkeypatch):
    """server.mcp._request replaced: records each loopback call and the
    visitor it was made for, and answers like the engine would."""
    calls = []
    answers = {}

    def fake(method, path, body=None, timeout=60.0):
        calls.append({"method": method, "path": path, "body": body, "visitor": context.current(),
                      "headers": mcp._hosted_headers()})
        for (m, p), value in answers.items():
            if m == method and path.startswith(p):
                return value(body) if callable(value) else value
        return {}

    monkeypatch.setattr(mcp, "_request", fake)
    monkeypatch.setattr(mcp, "_sleep", lambda s: None)
    fake.calls, fake.answers = calls, answers
    return fake


def _h(visitor=A, origin=ORIGIN, session=None):
    h = {"X-CK-Visitor": visitor, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if origin:
        h["Origin"] = origin
    if session:
        h["Mcp-Session-Id"] = session
    return h


def _rpc(client, method, params=None, *, msg_id=1, **h):
    msg = {"jsonrpc": "2.0", "method": method}
    if msg_id is not None:
        msg["id"] = msg_id
    if params is not None:
        msg["params"] = params
    return client.post("/mcp", content=json.dumps(msg), headers=_h(**h))


def _session(client, visitor=A):
    r = _rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "t", "version": "1"}}, visitor=visitor)
    assert r.status_code == 200
    return r.headers["mcp-session-id"]


def _call(client, sid, name, arguments=None, visitor=A):
    r = _rpc(client, "tools/call", {"name": name, "arguments": arguments or {}}, session=sid, visitor=visitor)
    assert r.status_code == 200
    return r.json()["result"]


def _text(result):
    return result["content"][0]["text"]


# ---- the transport ------------------------------------------------------------------


def test_initialize_returns_a_session(client):
    r = _rpc(client, "initialize", {"protocolVersion": "2025-06-18"})
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "clips-kitty"
    assert len(r.headers["mcp-session-id"]) >= 20


def test_notification_is_202(client):
    sid = _session(client)
    r = _rpc(client, "notifications/initialized", msg_id=None, session=sid)
    assert r.status_code == 202 and r.content == b""


def test_get_and_delete_are_405(client):
    assert client.get("/mcp", headers=_h()).status_code == 405
    assert client.delete("/mcp", headers=_h()).status_code == 405


@pytest.mark.parametrize("origin", ["https://evil.example", "http://clips-kitty-fire-kitty.web.app", None])
def test_bad_or_missing_origin_is_403(client, origin):
    r = _rpc(client, "initialize", {}, origin=origin)
    assert r.status_code == 403


def test_second_origin_is_allowed(client):
    assert _rpc(client, "initialize", {}, origin="https://clips-kitty-fire-kitty.firebaseapp.com").status_code == 200


def test_v2_probe_falls_back(client):
    """The v2 client's first request is a 2026-07-28 server/discover with no
    session. A 400 with a JSON-RPC error body is what makes it fall back to
    initialize (its probe classifier reads any such error as 'legacy')."""
    r = _rpc(client, "server/discover", {"_meta": {}})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == mcp.INVALID_REQUEST


def test_unknown_or_other_visitors_session_is_404(client):
    sid = _session(client, visitor=A)
    assert _rpc(client, "tools/list", session="nope").status_code == 404
    assert _rpc(client, "tools/list", session=sid, visitor=B).status_code == 404
    assert _rpc(client, "tools/list", session=sid, visitor=A).status_code == 200


def test_expired_session_is_404(client, monkeypatch):
    sid = _session(client)
    monkeypatch.setattr(mcp_http, "_clock", lambda: 10 ** 12)
    assert _rpc(client, "tools/list", session=sid).status_code == 404


def test_bad_json_is_a_parse_error(client):
    r = client.post("/mcp", content="{nope", headers=_h())
    assert r.status_code == 400 and r.json()["error"]["code"] == mcp.PARSE_ERROR


def test_ping(client):
    sid = _session(client)
    assert _rpc(client, "ping", session=sid).json()["result"] == {}


# ---- the tools the web sees ----------------------------------------------------------


def test_tools_list_is_the_offered_set(client):
    sid = _session(client)
    tools = _rpc(client, "tools/list", session=sid).json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == set(mcp_http.OFFERED_TOOLS)
    assert names <= {t["name"] for t in mcp.TOOLS}  # every offered tool exists
    assert not names & agent.HUMAN_ONLY
    by = {t["name"]: t for t in tools}
    qprops = by["queue_video"]["inputSchema"]["properties"]
    assert "publish_when_done" not in qprops and "watermark" not in qprops and "url" in qprops
    assert all("handler" not in t for t in tools)
    # The MCP server's own list is untouched.
    full = next(t for t in mcp.TOOLS if t["name"] == "queue_video")
    assert "publish_when_done" in full["inputSchema"]["properties"]


DESKTOP_QUEUE_TITLE = "Clip a video or stream"
DESKTOP_QUEUE_TEXT = (
    "Hand Clips Kitty a YouTube, Twitch or Kick link and it finds the moments worth "
    "posting, crops them to vertical and captions them, all on this computer. "
    "Returns a job id; processing a long stream takes a while."
)


def test_queue_video_speaks_of_the_sample_or_an_upload_in_the_web_demo(client):
    sid = _session(client)
    tools = _rpc(client, "tools/list", session=sid).json()["result"]["tools"]
    q = next(t for t in tools if t["name"] == "queue_video")
    words = " ".join([q["title"], q["description"], q["inputSchema"]["properties"]["url"]["description"]])
    for banned in ("YouTube", "Twitch", "Kick", "link", "this computer", "stream"):
        assert banned not in words, banned
    assert "sample:<name>" in q["description"] and "upload:<video_id>" in q["description"]
    assert "sample:<name>" in q["inputSchema"]["properties"]["url"]["description"]
    assert q["inputSchema"]["properties"]["url"]["type"] == "string"


def test_queue_video_desktop_text_is_unchanged(client):
    mcp_http.offered_tools()  # building the web list must not touch the shared one
    full = next(t for t in mcp.TOOLS if t["name"] == "queue_video")
    assert full["title"] == DESKTOP_QUEUE_TITLE
    assert full["description"] == DESKTOP_QUEUE_TEXT
    assert full["inputSchema"]["properties"]["url"]["description"] == "YouTube, Twitch or Kick link"
    desktop = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    dq = next(t for t in desktop["result"]["tools"] if t["name"] == "queue_video")
    assert dq["description"] == DESKTOP_QUEUE_TEXT and dq["title"] == DESKTOP_QUEUE_TITLE


def test_offered_tools_helper_matches(client):
    assert {t["name"] for t in mcp_http.offered_tools()} == set(mcp_http.OFFERED_TOOLS)


@pytest.mark.parametrize("name", sorted(agent.HUMAN_ONLY))
def test_human_only_tools_need_the_click(client, engine, name):
    sid = _session(client)
    result = _call(client, sid, name, {"clip_ids": [1]})
    assert _text(result) == mcp_http.NEEDS_CLICK
    assert "schedule_clips_plan" not in _text(result) and "owner's click" in _text(result)
    assert engine.calls == []


@pytest.mark.parametrize("name", ["start_queue", "export_clip", "queue_local_file", "schedule_clips_plan",
                                  "engine_status", "woopsocial_status", "uploadpost_status", "made_up"])
def test_hidden_tools_are_not_part_of_the_demo(client, engine, name):
    sid = _session(client)
    result = _call(client, sid, name, {})
    assert result["isError"] is True and _text(result) == mcp_http.NOT_IN_DEMO
    assert engine.calls == []


def test_queue_video_drops_publish_when_done(client, engine):
    engine.answers[("POST", "/jobs")] = {"job_id": 5}
    sid = _session(client)
    result = _call(client, sid, "queue_video", {"url": "sample:gta6", "focus": "the bank robbery",
                                                "publish_when_done": ["youtube"]})
    body = next(c["body"] for c in engine.calls if c["path"] == "/jobs")
    assert "then" not in body and body["url"] == "sample:gta6" and body["focus"] == "the bank robbery"
    assert "Queued as job 5" in _text(result)
    assert mcp_http.NEEDS_CLICK in _text(result) and agent.NEEDS_CLICK not in _text(result)


def test_queue_video_takes_only_sample_or_upload(client, engine):
    sid = _session(client)
    result = _call(client, sid, "queue_video", {"url": "https://www.youtube.com/watch?v=x"})
    assert result["isError"] is True and _text(result) == mcp_http.NO_DOWNLOADS
    assert engine.calls == []


def test_queue_video_has_no_branding(client, engine):
    engine.answers[("POST", "/jobs")] = {"job_id": 6}
    sid = _session(client)
    result = _call(client, sid, "queue_video", {"url": "upload:local_1", "watermark": "my logo"})
    assert [c["path"] for c in engine.calls] == ["/jobs"]  # never GET /branding
    assert mcp_http.NO_BRANDING in _text(result)


HYPERFRAMES_TOOLS = ("hyperframes_catalog", "hyperframes_guide", "add_animation", "remove_animations")


def test_tools_list_has_no_hyperframes_tools(client):
    sid = _session(client)
    tools = _rpc(client, "tools/list", session=sid).json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert not names & set(HYPERFRAMES_TOOLS)
    assert not set(mcp_http.OFFERED_TOOLS) & set(HYPERFRAMES_TOOLS)
    # The desktop MCP server still has every one of them.
    assert set(HYPERFRAMES_TOOLS) <= {t["name"] for t in mcp.TOOLS}


@pytest.mark.parametrize("name", HYPERFRAMES_TOOLS)
def test_hyperframes_tools_are_not_part_of_the_demo(client, engine, name):
    sid = _session(client)
    args = {"clip_id": 1, "block": "lower-third"} if name == "add_animation" else {"clip_id": 1}
    result = _call(client, sid, name, args)
    assert result["isError"] is True and _text(result) == "That is not part of the web demo."
    assert engine.calls == []


def test_box_message_limit(client, engine, monkeypatch):
    monkeypatch.setenv("CK_LIMIT_BOX_MESSAGE", "2")
    engine.answers[("GET", "/videos")] = []
    sid = _session(client)
    assert _call(client, sid, "list_videos")["isError"] is False
    assert _call(client, sid, "list_videos")["isError"] is False
    third = _call(client, sid, "list_videos")
    assert third["isError"] is True and _text(third) == mcp_http.TOO_MANY
    # Another visitor has their own count.
    sid_b = _session(client, visitor=B)
    assert _call(client, sid_b, "list_videos", visitor=B)["isError"] is False


def test_youtube_plan_carries_its_items_and_posts_nothing(client, engine):
    plan = {"items": [{"clip_id": 3, "title": "Best play", "description": "d", "privacy": "public",
                       "publish_at": None}], "warnings": []}
    engine.answers[("POST", "/publish/plan")] = plan
    sid = _session(client)
    result = _call(client, sid, "publish_plan",
                   {"clip_ids": [3], "start_at": "2026-11-30T10:00:00-05:00", "every_hours": 2, "privacy": "private"})
    assert result["structuredContent"] == plan
    planned = [c for c in engine.calls if c["path"] == "/publish/plan"]
    # Public, right away: the schedule and the privacy never reach the engine.
    assert planned and all(c["body"] == {"clip_ids": [3]} for c in planned)
    assert not any(c["path"] == "/publish/plan/execute" for c in engine.calls)  # nothing posted
    text = _text(result)
    assert "publish_plan_execute" not in text
    assert "straight to YouTube" in text and "owner" in text


def test_each_tool_call_carries_the_visitor_over_loopback(client, engine):
    engine.answers[("GET", "/videos")] = []
    sid = _session(client)
    _call(client, sid, "list_videos")
    call = engine.calls[-1]
    assert call["visitor"] == A
    # The page's own address rides along, so the per-IP limits count the call.
    assert call["headers"] == {"X-CK-Internal": context.INTERNAL_SECRET, "X-CK-Visitor": A,
                               "X-CK-Client-IP": "testclient"}


def test_engine_refusal_reads_plainly(client, monkeypatch):
    import io
    import urllib.error

    def refuse(method, path, body=None, timeout=60.0):
        raise urllib.error.HTTPError(path, 404, "Not Found", {}, io.BytesIO(b'{"detail": "Not part of the web demo."}'))

    monkeypatch.setattr(mcp, "_request", refuse)
    sid = _session(client)
    result = _call(client, sid, "list_videos")
    assert result["isError"] is True and "Not part of the web demo." in _text(result)
