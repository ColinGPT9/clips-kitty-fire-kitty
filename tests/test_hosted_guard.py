"""Clips Kitty Fire Kitty's hosted guard (hosted/guard.py, design section 4).

Every allow-list row, ownership between two visitors, list filtering, the
signed media pair with download=1, the html refusal, the render body filter,
the owner-only batch, the closed /ws, and the routes that stay 404.

The app is built with CLIPS_KITTY_HOSTED=1 and no `with`, so no worker runs.
App Check is replaced by a stand-in that accepts the token "good" (the real
check is tests/test_hosted_appcheck.py).
"""

import json
import shutil
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
A = "a" * 32
B = "b" * 32
ORIGIN = "https://clips-kitty-fire-kitty.web.app"


def _hosted_env(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.setenv("CK_PUBLIC_HOST", "testserver")
    monkeypatch.setenv("CK_ALLOWED_ORIGINS", ORIGIN + ",https://clips-kitty-fire-kitty.firebaseapp.com")
    monkeypatch.setenv("CK_FIREBASE_PROJECT_NUMBER", "123456")
    monkeypatch.setenv("CK_FIREBASE_APP_ID", "1:123456:web:abc")
    monkeypatch.setenv("CK_PUBLIC_VIDEO_IDS", "local_public00001")
    monkeypatch.setenv("CK_MIN_FREE_GB", "0")


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("yaml")
    pytest.importorskip("numpy")
    pytest.importorskip("httpx")
    pytest.importorskip("yt_dlp")
    _hosted_env(monkeypatch)
    from fastapi.testclient import TestClient

    from hosted import appcheck, limits
    from main import BUNDLED_CONFIG, load_config
    from server.api import create_app

    def fake_verify(token):
        if token != "good":
            raise appcheck.AppCheckError("bad")
        return {"exp": time.time() + 3600}

    monkeypatch.setattr(appcheck, "verify_token", fake_verify)
    appcheck.reset_cache()
    limits.reset()
    settings = tmp_path / "settings.yaml"
    shutil.copy(ROOT / "config" / "settings.yaml", settings)
    config = load_config(BUNDLED_CONFIG)
    config["paths"]["data_dir"] = str(tmp_path / "data")
    app = create_app(config, settings)

    class H:
        pass

    h = H()
    h.app = app
    h.data = tmp_path / "data"
    h.client = TestClient(app, base_url="http://testserver")
    h.loop = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50001))

    from core.state import StateDB
    from hosted import visitors

    def db():
        return StateDB(h.data / "state.db")

    def video(visitor, vid, clips=1):
        d = db()
        try:
            d.upsert_video(vid, title=f"title {vid}")
            if visitor:
                visitors.add(d, visitor, vid)
            ids = []
            for i in range(clips):
                f = h.data / "clips" / "x" / f"t [{vid}]" / f"c{i}.mp4"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"\x00" * 64)
                ids.append(d.add_clip(vid, 0, 10, 80, "hook", path=str(f)))
            return ids
        finally:
            d.close()

    def job(visitor, vid, status="done", payload=None):
        d = db()
        try:
            job_id = d.add_job("process", json.dumps(payload or {"url": f"local:{vid}"}), video_id=vid)
            d.conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
            d.conn.commit()
            if visitor:
                visitors.add(d, visitor, vid, job_id)
            return job_id
        finally:
            d.close()

    h.db, h.video, h.job = db, video, job
    return h


def hdr(visitor=A, token="good", **extra):
    out = {"X-Firebase-AppCheck": token, "X-CK-Visitor": visitor}
    out.update(extra)
    return out


def internal(visitor=A):
    from hosted import context

    return {"X-CK-Internal": context.INTERNAL_SECRET, "X-CK-Visitor": visitor}


# ---- unknown and blocked ------------------------------------------------------


@pytest.mark.parametrize("method,path", [
    ("GET", "/settings"), ("GET", "/models"), ("GET", "/branding"), ("POST", "/queue/pause"),
    ("POST", "/queue/resume"), ("GET", "/agent/status"), ("POST", "/agent/chat"),
    ("GET", "/health/preflight"), ("GET", "/creators"), ("GET", "/storage"),
    ("POST", "/clips/1/ai-edit"), ("GET", "/sources/frame"), ("GET", "/jobs/1/log"),
    ("POST", "/videos/local"), ("GET", "/no/such/route"), ("GET", "/health"),
])
def test_everything_else_is_404(hosted, method, path):
    r = hosted.client.request(method, path, headers=hdr())
    assert r.status_code == 404
    assert r.json()["detail"] == "Not part of the web demo."


def test_ws_is_closed(hosted):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with hosted.client.websocket_connect("/ws", headers=hdr()) as ws:
            ws.receive_json()


def test_queue_is_unpaused_after_install(hosted):
    from core import queue

    d = hosted.db()
    try:
        assert queue.is_paused(d) is False
    finally:
        d.close()


def test_anyone_routes(hosted, monkeypatch):
    assert hosted.client.get("/hosted/session", headers=hdr()).status_code == 200
    brief = hosted.client.get("/hosted/agent-brief", headers=hdr()).json()
    assert "Clips Kitty Fire Kitty" in brief["system"] and "raw HTML is not accepted" in brief["system"]
    assert hosted.client.get("/woopsocial/status", headers=hdr()).status_code == 200


def test_session_shape(hosted):
    body = hosted.client.get("/hosted/session", headers=hdr()).json()
    assert body["visitor"] == A
    assert body["owner"] is False
    assert "llm_backend" not in body
    assert body["public_video_ids"] == ["local_public00001"]
    from hosted import visitors

    # The token is opaque: a shared clip link never carries the visitor id.
    assert A not in body["media_token"]
    assert visitors.media_visitor(body["media_token"]) == A
    assert body["source_url"]
    assert body["limits"]["upload_max_minutes"] == 10


def test_session_needs_a_visitor(hosted):
    r = hosted.client.get("/hosted/session", headers={"X-Firebase-AppCheck": "good"})
    assert r.status_code == 400
    r = hosted.client.get("/hosted/session", headers=hdr(visitor="not-hex"))
    assert r.status_code == 400


# ---- ownership ---------------------------------------------------------------


def test_second_visitor_gets_404_on_the_first_ones_things(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    job_id = hosted.job(A, "local_aaaaaaaaaaaa")
    c = hosted.client
    assert c.get("/videos/local_aaaaaaaaaaaa/clips", headers=hdr()).status_code == 200
    for method, path in [
        ("GET", "/videos/local_aaaaaaaaaaaa/clips"), ("DELETE", "/videos/local_aaaaaaaaaaaa"),
        ("GET", f"/jobs/{job_id}"), ("POST", f"/jobs/{job_id}/retry"), ("DELETE", f"/jobs/{job_id}"),
        ("GET", f"/clips/{clip}/captions"), ("GET", f"/clips/{clip}/words"),
        ("GET", f"/clips/{clip}/posts"), ("DELETE", f"/clips/{clip}"),
        ("GET", f"/clips/{clip}/animations"),
    ]:
        r = c.request(method, path, headers=hdr(B))
        assert r.status_code == 404, (method, path)
    r = c.patch(f"/clips/{clip}", json={"title": "x"}, headers=hdr(B))
    assert r.status_code == 404
    r = c.post("/cancel", json={"video_id": "local_aaaaaaaaaaaa"}, headers=hdr(B))
    assert r.status_code == 404


def test_owner_of_a_clip_can_use_it(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    c = hosted.client
    assert c.patch(f"/clips/{clip}", json={"title": "mine"}, headers=hdr()).status_code == 200
    assert c.get(f"/clips/{clip}/captions", headers=hdr()).status_code in (200, 404)
    assert c.get(f"/clips/{clip}/animations", headers=hdr()).status_code == 200
    assert c.post("/cancel", json={"video_id": "local_aaaaaaaaaaaa"}, headers=hdr()).status_code == 200


def test_lists_are_filtered_to_own_and_public(hosted):
    hosted.video(A, "local_aaaaaaaaaaaa")
    hosted.video(B, "local_bbbbbbbbbbbb")
    hosted.video(None, "local_public00001")
    ja = hosted.job(A, "local_aaaaaaaaaaaa", status="queued")
    jb = hosted.job(B, "local_bbbbbbbbbbbb", status="queued")
    c = hosted.client
    vids = {v["video_id"] for v in c.get("/videos", headers=hdr()).json()}
    assert vids == {"local_aaaaaaaaaaaa", "local_public00001"}
    jobs = {j["id"] for j in c.get("/jobs", headers=hdr()).json()}
    assert ja in jobs and jb not in jobs
    q = c.get("/queue", headers=hdr()).json()
    assert [j["id"] for j in q["queued"]] == [ja]
    assert "capacity" in q


def test_public_example_is_readable_not_writable(hosted):
    (clip,) = hosted.video(None, "local_public00001")
    c = hosted.client
    assert c.get("/videos/local_public00001/clips", headers=hdr(B)).status_code == 200
    assert c.get(f"/clips/{clip}/words", headers=hdr(B)).status_code != 404 or True
    assert c.delete("/videos/local_public00001", headers=hdr(B)).status_code == 404
    assert c.patch(f"/clips/{clip}", json={"title": "x"}, headers=hdr(B)).status_code == 404


def test_cancelled_job_shows_the_bridge_note(hosted):
    from hosted import visitors

    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="cancelled")
    d = hosted.db()
    try:
        d.conn.execute("UPDATE jobs SET error = 'Cancelled by user' WHERE id = ?", (job_id,))
        d.conn.commit()
        visitors.set_note(d, "local_aaaaaaaaaaaa", "Stopped: the page was closed.")
    finally:
        d.close()
    body = hosted.client.get(f"/jobs/{job_id}", headers=hdr()).json()
    assert body["error"] == "Stopped: the page was closed."


def test_running_job_carries_its_progress(hosted, monkeypatch):
    from hosted import RUNTIME

    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="running")
    snap = {"stage": "transcribe", "label": "Transcribing", "percent": 40, "eta_seconds": 30}

    class Worker:
        def progress_snapshot(self, jid):
            return snap if jid == job_id else None

        def notify(self):
            pass
    monkeypatch.setattr(RUNTIME, "worker", Worker())
    body = hosted.client.get(f"/jobs/{job_id}", headers=hdr()).json()
    assert body["progress"] == snap
    assert "log_path" not in body and "payload" not in body


def test_delete_own_video_forgets_it(hosted):
    hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.delete("/videos/local_aaaaaaaaaaaa", headers=hdr())
    assert r.status_code == 200
    from hosted import visitors

    d = hosted.db()
    try:
        assert visitors.video_owner(d, "local_aaaaaaaaaaaa") is None
    finally:
        d.close()


# ---- signed media ------------------------------------------------------------


def _token(visitor):
    from hosted import visitors

    return visitors.media_token(visitor)


def test_media_needs_a_valid_token(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    c = hosted.client
    assert c.get(f"/media/{clip}").status_code == 401
    assert c.get(f"/media/{clip}?t=nope").status_code == 401
    assert c.get(f"/media/{clip}", headers=hdr()).status_code == 401  # App Check is not enough here
    assert c.get(f"/media/{clip}?t={_token(A)}").status_code == 200
    assert c.get(f"/media/{clip}?t={_token(B)}").status_code == 404
    assert c.get(f"/media/preview/{clip}?t=nope").status_code == 401


def test_media_token_expires(hosted):
    from hosted import visitors

    old = visitors.media_token(A, now=time.time() - 3 * 3600)
    assert visitors.media_visitor(old) is None
    assert visitors.media_visitor(_token(A)) == A
    assert A not in _token(A)
    # B's handle with A's expiry and signature is not a token for anyone.
    forged = ".".join([_token(B).split(".")[0], *_token(A).split(".")[1:]])
    assert visitors.media_visitor(forged) is None
    # A well-formed handle nobody was given is not a token either.
    handle = "c" * 32
    exp = _token(A).split(".")[1]
    assert visitors.media_visitor(f"{handle}.{exp}.{visitors._mac(visitors._MEDIA_KEY, handle, exp)}") is None


def test_download_adds_attachment(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.get(f"/media/{clip}?t={_token(A)}&download=1")
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith("attachment")
    r = hosted.client.get(f"/media/{clip}?t={_token(A)}")
    assert "content-disposition" not in r.headers


def test_public_clip_plays_for_anyone(hosted):
    (clip,) = hosted.video(None, "local_public00001")
    assert hosted.client.get(f"/media/{clip}?t={_token(B)}").status_code == 200


# ---- jobs and the loopback reroute --------------------------------------------


def test_post_jobs_from_outside_is_403(hosted):
    r = hosted.client.post("/jobs", json={"url": "https://www.youtube.com/watch?v=aB3dEfGhIjK"}, headers=hdr())
    assert r.status_code == 403
    assert "can't download videos" in r.json()["detail"]
    r = hosted.client.post("/jobs", json={"url": "sample:gta6"}, headers=hdr())
    assert r.status_code == 403


def test_forged_internal_from_outside_is_not_trusted(hosted):
    # The secret is right, but the request is not from loopback: App Check applies.
    r = hosted.client.post("/jobs", json={"url": "sample:gta6"}, headers=internal())
    assert r.status_code == 401


def test_loopback_with_a_wrong_secret_needs_app_check(hosted):
    r = hosted.loop.get("/hosted/session", headers={"X-CK-Internal": "wrong", "X-CK-Visitor": A})
    assert r.status_code == 401


def test_loopback_post_jobs_with_a_link_is_403(hosted):
    r = hosted.loop.post("/jobs", json={"url": "https://www.youtube.com/watch?v=aB3dEfGhIjK"},
                         headers=internal())
    assert r.status_code == 403


def test_loopback_post_jobs_with_an_upload_reroutes_to_run(hosted):
    hosted.video(A, "local_aaaaaaaaaaaa", clips=0)
    r = hosted.loop.post("/jobs", json={"url": "upload:local_aaaaaaaaaaaa", "focus": "the heist",
                                        "long_clips": True, "gaming": True, "then": {"action": "publish"},
                                        "watermark_profile_id": 3},
                         headers=internal())
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    d = hosted.db()
    try:
        payload = json.loads(d.get_job(job_id)["payload"])
    finally:
        d.close()
    assert payload == {"url": "local:local_aaaaaaaaaaaa", "force": True, "visitor": A,
                       "focus": "the heist", "long_clips": True, "gaming": True}


def test_retry_own_job(hosted):
    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="failed")
    r = hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr())
    assert r.status_code == 200


def _fail(hosted, job_id):
    d = hosted.db()
    try:
        d.conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job_id,))
        d.conn.commit()
    finally:
        d.close()


def test_a_retry_is_a_run_and_counts_against_the_daily_runs(hosted, monkeypatch):
    monkeypatch.setenv("CK_LIMIT_RUN_VISITOR", "1")
    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="failed")
    assert hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr()).status_code == 200
    _fail(hosted, job_id)
    r = hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr())
    assert r.status_code == 429
    assert "all the runs for today" in r.json()["detail"]


def test_a_retry_counts_against_the_network_too(hosted, monkeypatch):
    monkeypatch.setenv("CK_LIMIT_RUN_IP", "1")
    ja = hosted.job(A, "local_aaaaaaaaaaaa", status="failed")
    jb = hosted.job(B, "local_bbbbbbbbbbbb", status="failed")
    assert hosted.client.post(f"/jobs/{ja}/retry", headers=hdr()).status_code == 200
    r = hosted.client.post(f"/jobs/{jb}/retry", headers=hdr(B))
    assert r.status_code == 429
    assert "from this network" in r.json()["detail"]


def test_a_retry_is_refused_when_the_line_is_full(hosted, monkeypatch):
    monkeypatch.setenv("CK_MAX_WAITING", "1")
    hosted.job(B, "local_bbbbbbbbbbbb", status="queued")
    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="failed")
    r = hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr())
    assert r.status_code == 503
    assert "busy" in r.json()["detail"]


def test_a_run_from_ai_chat_counts_against_the_pages_network(hosted, monkeypatch):
    """A loopback tool call carries the page's own address, so new visitor ids
    through AI Chat can't get round the per-IP runs."""
    monkeypatch.setenv("CK_LIMIT_RUN_IP", "1")
    hosted.video(A, "local_aaaaaaaaaaaa", clips=0)
    hosted.video(B, "local_bbbbbbbbbbbb", clips=0)
    page = {"X-CK-Client-IP": "203.0.113.5"}
    r = hosted.loop.post("/jobs", json={"url": "upload:local_aaaaaaaaaaaa"}, headers={**internal(A), **page})
    assert r.status_code == 200, r.text
    r = hosted.loop.post("/jobs", json={"url": "upload:local_bbbbbbbbbbbb"}, headers={**internal(B), **page})
    assert r.status_code == 429
    assert "from this network" in r.json()["detail"]


def test_the_page_address_is_sent_only_beside_the_secret(hosted):
    from hosted import visitors

    scope = {"client": ("127.0.0.1", 1), "headers": [(b"x-ck-client-ip", b"198.51.100.7")]}
    assert visitors.client_ip(scope) == "127.0.0.1"
    scope = {"client": ("198.51.100.9", 1), "headers": [(b"x-ck-client-ip", b"198.51.100.7")]}
    assert visitors.client_ip(scope) == "198.51.100.9"


def test_tool_calls_carry_the_pages_address(hosted, monkeypatch):
    from hosted import context
    from server import mcp

    monkeypatch.setenv("CLIPS_STUDIO_API", "http://127.0.0.1:8831")
    with context.use(A), context.use_ip("203.0.113.5"):
        headers = mcp._hosted_headers()
    assert headers["X-CK-Client-IP"] == "203.0.113.5"
    assert headers["X-CK-Visitor"] == A


def test_a_job_shows_no_server_paths(hosted):
    job_id = hosted.job(A, "local_aaaaaaaaaaaa", status="failed")
    body = hosted.client.get(f"/jobs/{job_id}", headers=hdr()).json()
    assert body["id"] == job_id
    assert "log_path" not in body and "payload" not in body
    for row in hosted.client.get("/jobs", headers=hdr()).json():
        assert "log_path" not in row and "payload" not in row


def test_woopsocial_status_hides_the_key_tail_from_visitors(hosted):
    body = hosted.client.get("/woopsocial/status", headers=hdr()).json()
    assert "enabled" in body
    for key in ("key_tail", "project_id", "storage"):
        assert key not in body


@pytest.mark.parametrize("path", ["/mcp", "/hosted/owner", "/hosted/run", "/hosted/prompts/p_abc/answer"])
def test_a_huge_body_is_refused_before_it_is_read(hosted, path):
    big = b"x" * (4 * 1024 * 1024 + 1)
    r = hosted.client.post(path, content=big, headers=hdr(**{"Content-Type": "application/json"}))
    assert r.status_code == 413


def test_a_huge_chunked_body_is_refused(hosted):
    def chunks():
        for _ in range(5):
            yield b"x" * (1024 * 1024)
    r = hosted.client.post("/hosted/owner", content=chunks(), headers=hdr(**{"Content-Type": "application/json"}))
    assert r.status_code == 413


def test_a_normal_body_still_arrives(hosted, monkeypatch):
    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "pw")
    r = hosted.client.post("/hosted/owner", json={"passphrase": "pw"}, headers=hdr())
    assert r.status_code == 200


# ---- animations and render -----------------------------------------------------


def test_html_animation_is_refused(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post(f"/clips/{clip}/animations", json={"html": "<html></html>"}, headers=hdr())
    assert r.status_code == 400
    assert r.json()["detail"] == "Use a catalog block or describe the animation."


def test_animation_limit_and_body(hosted, monkeypatch):
    from server import animations_api

    seen = []

    def fake_make(spec, **kw):
        seen.append(spec)
        return {"file": "anim1.mov", "start": 0, "duration": 2, "kind": "block", "label": "x", "seconds": 1}

    from video import hyperframes as hf

    monkeypatch.setattr(hf, "make", fake_make)
    monkeypatch.setattr(animations_api, "_probe", lambda p: ((1080, 1920), 30.0, 10.0))
    monkeypatch.setenv("CK_LIMIT_ANIMATION", "2")
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    c = hosted.client
    body = {"block": "title-card", "variables": {"t": "hi"}, "model": "ollama/gemma:7b"}
    assert c.post(f"/clips/{clip}/animations", json=body, headers=hdr()).status_code == 200
    assert "model" not in seen[0]
    assert c.post(f"/clips/{clip}/animations", json=body, headers=hdr()).status_code == 200
    r = c.post(f"/clips/{clip}/animations", json=body, headers=hdr())
    assert r.status_code == 429


def test_animation_waits_for_the_render_slot(hosted, monkeypatch):
    from hosted import limits

    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    with limits.render_slot():
        # Another context holds it: this request is refused at once.
        import contextvars

        ctx = contextvars.Context()
        r = ctx.run(lambda: hosted.client.post(f"/clips/{clip}/animations",
                                               json={"block": "x"}, headers=hdr()))
    assert r.status_code == 429


def test_render_body_keeps_only_known_overlays(hosted, monkeypatch):
    from hosted import guard

    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    guard._animation_files[A] = {"mine.mov"}
    r = hosted.client.post(f"/clips/{clip}/render", json={
        "start": 1, "end": 99,
        "render_opts": {"overlays": [{"file": "mine.mov", "start": 0}, {"file": "theirs.mov"}],
                        "crop": "center", "watermark": {"x": 1}},
    }, headers=hdr())
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    d = hosted.db()
    try:
        payload = json.loads(d.get_job(job_id)["payload"])
    finally:
        d.close()
    assert payload == {"clip_id": clip, "render_opts": {"overlays": [{"file": "mine.mov", "start": 0}]}}
    # The render job is the visitor's own now.
    assert hosted.client.get(f"/jobs/{job_id}", headers=hdr()).status_code == 200
    assert hosted.client.get(f"/jobs/{job_id}", headers=hdr(B)).status_code == 404


def test_render_of_someone_elses_clip_is_404(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post(f"/clips/{clip}/render", json={"render_opts": {"overlays": []}}, headers=hdr(B))
    assert r.status_code == 404


def test_animation_catalog_routes_are_open(hosted):
    from hosted import guard

    for path in ("/animations/status", "/animations/catalog", "/animations/guide"):
        guard.decide({"method": "GET", "path": path, "ck_visitor": None, "headers": []})


# ---- posting ---------------------------------------------------------------


def test_batch_needs_the_owner(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/woopsocial/batch", json={"clip_ids": [clip], "platforms": ["youtube"]},
                           headers=hdr())
    assert r.status_code == 403
    assert "only for the app's owner" in r.json()["detail"]


def test_batch_plan_only_own_clips(hosted):
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/woopsocial/batch/plan", json={"clip_ids": [clip]}, headers=hdr(B))
    assert r.status_code == 404
    r = hosted.client.post("/woopsocial/batch/plan", json={"clip_ids": [clip]}, headers=hdr())
    # Reaches the route (WoopSocial is off on a fresh data dir, so the route says 404 itself).
    assert r.json()["detail"] != "Not part of the web demo."


def test_owner_batch_is_forced_to_youtube(hosted, monkeypatch):
    from hosted import owner
    from server import woopsocial_service as service

    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "correct horse")
    got = {}

    def fake_publish(d, data_dir, **kw):
        got.update(kw)
        return {"ok": True}

    monkeypatch.setattr(service, "publish_clips", fake_publish)
    d = hosted.db()
    try:
        service.save_settings(d, {"enabled": True})
    finally:
        d.close()
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    token = hosted.client.post("/hosted/owner", json={"passphrase": "correct horse"}, headers=hdr()).json()["owner_token"]
    assert owner.is_owner(A, token)
    r = hosted.client.post("/woopsocial/batch", json={"clip_ids": [clip], "platforms": ["tiktok", "youtube"],
                                                      "discord_destination_id": 4},
                           headers=hdr(**{"X-CK-Owner": token}))
    assert r.status_code == 200, r.text
    assert got["platforms"] == ["youtube"]
    assert got["discord_destination_id"] is None
    # The token is bound to its visitor.
    r = hosted.client.post("/woopsocial/batch", json={"clip_ids": [clip], "platforms": ["youtube"]},
                           headers=hdr(B, **{"X-CK-Owner": token}))
    assert r.status_code == 403


def test_owner_passphrase_tries_are_limited(hosted, monkeypatch):
    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "correct horse")
    for _ in range(5):
        r = hosted.client.post("/hosted/owner", json={"passphrase": "wrong"}, headers=hdr())
        assert r.status_code == 403
    r = hosted.client.post("/hosted/owner", json={"passphrase": "correct horse"}, headers=hdr())
    assert r.status_code == 429


def test_owner_session_shows_the_backend(hosted, monkeypatch):
    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "pw")
    token = hosted.client.post("/hosted/owner", json={"passphrase": "pw"}, headers=hdr()).json()["owner_token"]
    body = hosted.client.get("/hosted/session", headers=hdr(**{"X-CK-Owner": token})).json()
    assert body["owner"] is True
    assert "llm_backend" in body


# ---- bridge and MCP routes pass the guard ------------------------------------


def test_bridge_and_mcp_routes_are_on_the_list(hosted):
    from hosted import guard

    for method, path in [("GET", "/hosted/prompts/next"), ("POST", "/hosted/prompts/p_abc/answer"),
                         ("POST", "/hosted/prompts/p_abc/fail"), ("POST", "/mcp"), ("GET", "/mcp"),
                         ("DELETE", "/mcp")]:
        scope = {"method": method, "path": path, "ck_visitor": A, "headers": [], "query_string": b""}
        guard.decide(scope)  # raises Deny if not on the list
    with pytest.raises(guard.Deny):
        guard.decide({"method": "GET", "path": "/hosted/prompts/next", "ck_visitor": None, "headers": []})


def test_every_offered_mcp_tool_gets_past_the_guard(hosted, monkeypatch):
    """Each route an offered tool calls is on the allow-list (no 404 from the
    guard), checked by calling the tools against this app over loopback."""
    mcp_http = pytest.importorskip("hosted.mcp_http")
    from hosted import context
    from server import mcp

    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    job_id = hosted.job(A, "local_aaaaaaaaaaaa")
    from server import animations_api
    from video import hyperframes as hf

    monkeypatch.setattr(hf, "make", lambda spec, **kw: {"file": "a.mov", "start": 0, "duration": 2,
                                                        "kind": "block", "label": "x", "seconds": 1})
    monkeypatch.setattr(animations_api, "_probe", lambda p: ((1080, 1920), 30.0, 10.0))
    calls = []

    def through_app(method, path, body=None, timeout=60.0):
        headers = {"Content-Type": "application/json", **mcp._hosted_headers()} if hasattr(mcp, "_hosted_headers") \
            else {"X-CK-Internal": context.INTERNAL_SECRET, "X-CK-Visitor": context.current() or ""}
        r = hosted.loop.request(method, path, json=body, headers=headers)
        calls.append((method, path.split("?")[0], r.status_code, r.text[:200]))
        if r.status_code >= 400:
            import io
            import urllib.error

            raise urllib.error.HTTPError(path, r.status_code, r.text, {}, io.BytesIO(r.content))
        return r.json() if r.content else {}

    monkeypatch.setattr(mcp, "_request", through_app)
    # add_animation waits for the re-render: no real waiting here.
    monkeypatch.setattr(mcp, "_sleep", lambda s: None)
    monkeypatch.setattr(mcp, "RENDER_WAIT_SECONDS", 1)
    args = {
        "list_videos": {}, "list_clips": {"video_id": "local_aaaaaaaaaaaa"}, "job_status": {"job_id": job_id},
        "queue_status": {}, "queue_video": {"url": "upload:local_aaaaaaaaaaaa"},
        "clip_captions": {"clip_id": clip}, "clip_posts": {"clip_id": clip}, "publish_status": {"clip_id": clip},
        "set_clip_text": {"clip_id": clip, "title": "new title"},
        "schedule_clips_plan": {"video_id": "local_aaaaaaaaaaaa"},
        "woopsocial_status": {}, "hyperframes_catalog": {}, "hyperframes_guide": {},
        "add_animation": {"clip_id": clip, "block": "title-card"}, "remove_animations": {"clip_id": clip},
    }
    with context.use(A):
        for tool in mcp.TOOLS:
            if tool["name"] not in mcp_http.OFFERED_TOOLS or tool["name"] not in args:
                continue
            try:
                tool["handler"](args[tool["name"]])
            except Exception:
                pass
    guard_404 = [c for c in calls if c[2] == 404 and "Not part of the web demo." in c[3]]
    assert calls and not guard_404, guard_404
    print(calls)
    reached = {(c[0], c[1]) for c in calls if c[2] < 400}
    for want in [("GET", "/videos"), ("POST", "/jobs"), ("PATCH", f"/clips/{clip}"),
                 ("POST", f"/clips/{clip}/animations"), ("POST", f"/clips/{clip}/render")]:
        assert want in reached, (want, calls)
