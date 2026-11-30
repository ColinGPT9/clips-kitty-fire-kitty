"""Clips Kitty Fire Kitty: posting straight to YouTube Shorts with YouTube's own API.

The guard rows (a visitor can plan but never upload; the owner can; only
clips the caller can see; public, now; 10 uploads an hour; the channel
hidden from visitors; the sign-in routes closed), the plain words for a
missing or expired sign-in and a used-up quota, the MCP list and HUMAN_ONLY,
the model's note, the owner's device sign-in against a stand-in Google
(tests never reach Google), the saved token's permissions, and the deploy
scripts.
"""

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_hosted_guard import A, B, hdr, hosted  # noqa: F401  (hosted is a fixture)

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
CHANNEL = {"id": "UCtestchannel000000000", "title": "Test Channel", "handle": "@test"}
FULL = "https://www.googleapis.com/auth/youtube"


# ---- helpers ------------------------------------------------------------------


def _connect(h, *, expires_in_days=7):
    """What deploy/youtube-connect.sh leaves behind, without Google."""
    from core import secrets
    from hosted import youtube
    from publish.youtube_shorts import token_name_for
    from server import youtube_service as service

    secrets.save(h.data, token_name_for(CHANNEL["id"]),
                 {"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s",
                  "token_uri": "https://oauth2.googleapis.com/token", "scopes": [FULL]})
    d = h.db()
    try:
        service.add_account(d, CHANNEL, [FULL])
        service.save_settings(d, {"enabled": True, "privacy": "public"})
        now = datetime.now(timezone.utc) - timedelta(days=7 - expires_in_days)
        youtube.record_sign_in(d, now=now)
    finally:
        d.close()


def _clips(h, visitor, vid, n):
    """n clips of one video, each its own moment."""
    from hosted import visitors

    d = h.db()
    try:
        d.upsert_video(vid, title=f"title {vid}")
        visitors.add(d, visitor, vid)
        ids = []
        for i in range(n):
            f = h.data / "clips" / "x" / f"t [{vid}]" / f"m{i}.mp4"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(bytes(64))
            ids.append(d.add_clip(vid, i * 20, i * 20 + 10, 80, "hook", path=str(f)))
        return ids
    finally:
        d.close()


def _owner(h, monkeypatch, visitor=A):
    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "correct horse battery")
    r = h.client.post("/hosted/owner", json={"passphrase": "correct horse battery"}, headers=hdr(visitor))
    return {"X-CK-Owner": r.json()["owner_token"]}


def _jobs(h):
    d = h.db()
    try:
        return [dict(r) for r in d.conn.execute("SELECT * FROM publish_jobs ORDER BY id")]
    finally:
        d.close()


# ---- the guard: who may upload ------------------------------------------------


def test_a_visitor_can_never_upload(hosted):  # noqa: F811
    _connect(hosted)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr())
    assert r.status_code == 403
    assert "only for the app's owner" in r.json()["detail"]
    # A made-up owner token, or the owner's token from another visitor, is no better.
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]},
                           headers=hdr(**{"X-CK-Owner": "9999999999.abc"}))
    assert r.status_code == 403
    # Nor the MCP loopback: it never carries an owner token.
    from hosted import context

    r = hosted.loop.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]},
                         headers={"X-CK-Internal": context.INTERNAL_SECRET, "X-CK-Visitor": A})
    assert r.status_code == 403
    assert _jobs(hosted) == []


def test_owner_token_is_bound_to_its_visitor(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    owner = _owner(hosted, monkeypatch, A)
    (clip,) = hosted.video(B, "local_bbbbbbbbbbbb")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(B, **owner))
    assert r.status_code == 403


def test_the_owner_uploads_public_now(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/publish/plan/execute", json={"items": [
        {"clip_id": clip, "title": "  A great play  ", "privacy": "private",
         "publish_at": "2030-01-01T10:00:00-05:00", "channel_id": "UCsomeoneelse"}]},
        headers=hdr(**owner))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["clip_id"] for s in body["started"]] == [clip] and body["skipped"] == []
    (job,) = _jobs(hosted)
    request = json.loads(job["request"])
    assert request["privacy"] == "public"
    assert request["publish_at"] is None
    assert request["title"] == "A great play"
    assert request["channel_id"] == CHANNEL["id"]  # the connected channel, never one the page names


def test_the_owner_uploads_only_clips_he_can_see(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    (other,) = hosted.video(B, "local_bbbbbbbbbbbb")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": other}]}, headers=hdr(**owner))
    assert r.status_code == 404
    # The public example is one he can see.
    (public,) = hosted.video(None, "local_public00001")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": public}]}, headers=hdr(**owner))
    assert r.status_code == 200, r.text
    assert [j["clip_id"] for j in _jobs(hosted)] == [public]


def test_bad_or_too_many_items_are_refused(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    clips = _clips(hosted, A, "local_aaaaaaaaaaaa", 11)
    for body, status in [({"items": []}, 400), ({"items": "x"}, 400), ({"items": [{"clip_id": "x"}]}, 404),
                         ({"items": [{"clip_id": c} for c in clips]}, 400)]:
        r = hosted.client.post("/publish/plan/execute", json=body, headers=hdr(**owner))
        assert r.status_code == status, (body, r.text)
    assert _jobs(hosted) == []


def test_owner_uploads_are_limited_per_hour(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube

    monkeypatch.setenv("CK_LIMIT_OWNER_UPLOAD", "2")
    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    clips = _clips(hosted, A, "local_aaaaaaaaaaaa", 3)
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": c} for c in clips[:2]]},
                           headers=hdr(**owner))
    assert r.status_code == 200 and len(r.json()["started"]) == 2
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clips[2]}]}, headers=hdr(**owner))
    assert r.status_code == 429
    assert r.json()["detail"] == youtube.TOO_MANY_UPLOADS


# ---- plain words when posting is not ready ---------------------------------------


def test_connect_youtube_first(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube

    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(**owner))
    assert r.status_code == 409 and r.json()["detail"] == youtube.CONNECT_FIRST
    r = hosted.client.post("/publish/plan", json={"clip_ids": [clip]}, headers=hdr())
    assert r.status_code == 409 and r.json()["detail"] == youtube.CONNECT_FIRST
    status = hosted.client.get("/youtube/status", headers=hdr()).json()
    assert status == {"enabled": False, "ready": False, "message": youtube.CONNECT_FIRST}
    assert youtube.CONNECT_FIRST.startswith("Connect YouTube first")


def test_sign_in_again_after_seven_days(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube

    _connect(hosted, expires_in_days=-1)
    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(**owner))
    assert r.status_code == 409
    assert r.json()["detail"] == youtube.SIGN_IN_AGAIN
    assert "expires after 7 days in Testing mode" in youtube.SIGN_IN_AGAIN
    status = hosted.client.get("/youtube/status", headers=hdr(**owner)).json()
    assert status["ready"] is False and status["message"] == youtube.SIGN_IN_AGAIN
    assert status["sign_in_expires_at"]


def test_sign_in_again_after_a_refused_refresh(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube

    _connect(hosted)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    d = hosted.db()
    try:
        job = d.add_publish_job(clip, "{}", video_id="local_aaaaaaaaaaaa", start_s=0, end_s=10)
        d.finish_publish_job(job, "failed", error=youtube.SIGN_IN_AGAIN)
        status = youtube.current_status(d)
        assert youtube.readiness(d, status) == (False, youtube.SIGN_IN_AGAIN)
        # A new sign-in clears it.
        youtube.record_sign_in(d, now=datetime.now(timezone.utc) + timedelta(seconds=5))
        assert youtube.readiness(d, status) == (True, "")
    finally:
        d.close()


def test_expired_refresh_speaks_the_web_words(hosted):  # noqa: F811
    from hosted import youtube
    from publish import youtube_shorts

    before = youtube_shorts.EXPIRED_MESSAGE
    try:
        youtube.setup()
        assert youtube_shorts.EXPIRED_MESSAGE == youtube.SIGN_IN_AGAIN
    finally:
        youtube_shorts.EXPIRED_MESSAGE = before


def test_used_up_quota(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube
    from server import youtube_service as service

    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    d = hosted.db()
    try:
        ledger = service.load_ledger(d)
        ledger.record_quota_error()
        service.save_ledger(d, ledger)
    finally:
        d.close()
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(**owner))
    assert r.status_code == 429 and r.json()["detail"] == youtube.QUOTA_GONE
    # A plan still shows, with the route's own warning.
    r = hosted.client.post("/publish/plan", json={"clip_ids": [clip]}, headers=hdr())
    assert r.status_code == 200 and r.json()["warnings"]


# ---- planning --------------------------------------------------------------------


def test_anyone_plans_only_clips_they_can_see_and_nothing_is_made(hosted):  # noqa: F811
    _connect(hosted)
    (mine,) = hosted.video(A, "local_aaaaaaaaaaaa")
    (theirs,) = hosted.video(B, "local_bbbbbbbbbbbb")
    r = hosted.client.post("/publish/plan", json={"clip_ids": [theirs]}, headers=hdr())
    assert r.status_code == 404
    r = hosted.client.post("/publish/plan", json={"clip_ids": [mine, mine], "privacy": "private",
                                                  "start_at": "2030-01-01T10:00:00-05:00", "every_hours": 1},
                           headers=hdr())
    assert r.status_code == 200, r.text
    (item,) = r.json()["items"]
    assert item["clip_id"] == mine and item["privacy"] == "public" and item["publish_at"] is None
    assert _jobs(hosted) == []


def test_visitor_plans_are_limited(hosted, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CK_LIMIT_PUBLISH_PLAN", "2")
    _connect(hosted)
    (mine,) = hosted.video(A, "local_aaaaaaaaaaaa")
    for _ in range(2):
        assert hosted.client.post("/publish/plan", json={"clip_ids": [mine]}, headers=hdr()).status_code == 200
    assert hosted.client.post("/publish/plan", json={"clip_ids": [mine]}, headers=hdr()).status_code == 429


# ---- what a visitor sees ----------------------------------------------------------


def test_status_hides_the_channel_from_visitors(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    visitor = hosted.client.get("/youtube/status", headers=hdr()).json()
    assert visitor["enabled"] is True and visitor["connected"] is True and visitor["ready"] is True
    assert set(visitor) == {"enabled", "connected", "quota", "ready", "message"}
    assert set(visitor["quota"]) == {"remaining", "uploads_limit"}
    assert "Test Channel" not in json.dumps(visitor) and CHANNEL["id"] not in json.dumps(visitor)
    owner = hosted.client.get("/youtube/status", headers=hdr(**_owner(hosted, monkeypatch))).json()
    assert owner["channel"]["title"] == "Test Channel" and owner["ready"] is True
    assert "refresh_token" not in json.dumps(owner) and '"r"' not in json.dumps(owner)


def test_uploads_list_is_owner_only(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    assert hosted.client.get("/youtube/uploads", headers=hdr()).status_code == 403
    r = hosted.client.get("/youtube/uploads", headers=hdr(**_owner(hosted, monkeypatch)))
    assert r.status_code == 200


def test_clip_publish_shows_the_applied_privacy_and_hides_the_channel(hosted, monkeypatch):  # noqa: F811
    _connect(hosted)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    d = hosted.db()
    try:
        d.record_publish(clip, {"youtube_id": "abc123", "privacy": "public", "actual_privacy": "public",
                                "state": "uploaded", "channel_id": CHANNEL["id"], "channel_title": "Test Channel"})
        job = d.add_publish_job(clip, json.dumps({"channel_id": CHANNEL["id"]}), video_id="local_aaaaaaaaaaaa")
        d.finish_publish_job(job, "done", youtube_id="abc123")
    finally:
        d.close()
    body = hosted.client.get(f"/clips/{clip}/publish", headers=hdr()).json()
    assert body["upload"]["actual_privacy"] == "public" and body["upload"]["youtube_id"] == "abc123"
    assert "channel_title" not in body["upload"] and "channel_id" not in body["upload"]
    assert body["last_job"]["status"] == "done" and body["last_job"]["youtube_id"] == "abc123"
    assert set(body["last_job"]) == {"status", "error", "youtube_id", "updated_at"}
    owner = hosted.client.get(f"/clips/{clip}/publish", headers=hdr(**_owner(hosted, monkeypatch))).json()
    assert owner["upload"]["channel_title"] == "Test Channel"
    assert hosted.client.get(f"/clips/{clip}/publish", headers=hdr(B)).status_code == 404


@pytest.mark.parametrize("method,path", [
    ("POST", "/youtube/connect"), ("GET", "/youtube/connect"), ("PUT", "/youtube/credentials"),
    ("DELETE", "/youtube/credentials"), ("PATCH", "/youtube/settings"), ("POST", "/youtube/disconnect"),
    ("PATCH", "/youtube/default-account"), ("POST", "/clips/1/publish"), ("POST", "/publish/1/cancel"),
])
def test_sign_in_and_settings_routes_stay_closed(hosted, monkeypatch, method, path):  # noqa: F811
    r = hosted.client.request(method, path, headers=hdr(**_owner(hosted, monkeypatch)))
    assert r.status_code == 404 and r.json()["detail"] == "Not part of the web demo."


# ---- what the model sees ----------------------------------------------------------


def test_the_model_plans_but_never_uploads():
    pytest.importorskip("fastapi")
    from hosted import mcp_http, session
    from server import agent

    assert "publish_plan_execute" in agent.HUMAN_ONLY
    assert {"youtube_status", "publish_plan", "publish_status"} <= mcp_http.OFFERED_TOOLS
    assert not mcp_http.OFFERED_TOOLS & agent.HUMAN_ONLY
    assert not {"schedule_clips_plan", "woopsocial_status"} & mcp_http.OFFERED_TOOLS
    tools = {t["name"]: t for t in mcp_http.offered_tools()}
    plan = tools["publish_plan"]
    assert set(plan["inputSchema"]["properties"]) == {"clip_ids"}
    for text in (plan["description"], tools["youtube_status"]["description"], session.HOSTED_NOTE):
        assert "YouTube's own API" in text
        assert "WoopSocial" not in text and "yt-dlp" not in text and "\u2014" not in text
    assert "straight to YouTube Shorts" in session.HOSTED_NOTE and "publish_plan" in session.HOSTED_NOTE
    assert "owner" in plan["description"]


# ---- the uploader's scope and wording ---------------------------------------------


def test_the_full_youtube_scope_covers_upload_and_readonly():
    from publish.youtube_shorts import CONNECT_SCOPES, PLAYLIST_SCOPES, SCOPE_UPLOAD, covers

    assert covers([FULL], CONNECT_SCOPES) and covers([FULL], PLAYLIST_SCOPES)
    assert covers(CONNECT_SCOPES, CONNECT_SCOPES)
    assert not covers([SCOPE_UPLOAD], CONNECT_SCOPES)
    assert not covers(None, CONNECT_SCOPES)


def test_a_device_sign_in_token_loads_without_asking_again(tmp_path, monkeypatch):
    pytest.importorskip("google.oauth2.credentials")
    from core import secrets
    from hosted import youtube_connect
    from publish.youtube_shorts import YouTubeShortsPublisher, token_name_for

    monkeypatch.setattr(secrets, "backend_name", lambda: "file")
    user = youtube_connect.authorized_user("cid", "csecret", {"access_token": "at", "refresh_token": "rt",
                                                              "expires_in": 3599, "scope": FULL})
    secrets.save(tmp_path, token_name_for("UC1"), user)
    creds = YouTubeShortsPublisher(data_dir=tmp_path, channel_id="UC1").credentials()
    assert creds.valid and creds.refresh_token == "rt"


def test_the_private_lock_wording_is_gone():
    text = (ROOT / "publish" / "youtube_shorts.py").read_text(encoding="utf-8")
    assert "locks every video uploaded through it to private" not in text
    assert "no longer locked to private" in text
    api = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    assert "has not passed YouTube's compliance\naudit" not in api and "compliance audit" not in api.lower()


# ---- the owner's device sign-in, against a stand-in Google -------------------------


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakeGoogle:
    """The device code, token and channels endpoints. Records every call."""

    def __init__(self, token_answers, channel=(200, {"items": [{"id": CHANNEL["id"], "snippet": {
            "title": CHANNEL["title"], "customUrl": CHANNEL["handle"]}}]}), device=None):
        self.calls = []
        self.token_answers = list(token_answers)
        self.channel = channel
        self.device = device or (200, {"device_code": "DEV", "user_code": "ABCD-EFGH",
                                       "verification_url": "https://www.google.com/device",
                                       "expires_in": 1800, "interval": 5})

    def post(self, url, data=None, timeout=None):
        self.calls.append(("POST", url, dict(data or {})))
        if url.endswith("/device/code"):
            return _Resp(*self.device)
        return _Resp(*self.token_answers.pop(0))

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, dict(headers or {})))
        return _Resp(*self.channel)


TOKEN_OK = (200, {"access_token": "ya29.SECRETACCESS", "refresh_token": "1//SECRETREFRESH",
                  "expires_in": 3599, "scope": FULL, "token_type": "Bearer"})


def _run_connect(tmp_path, monkeypatch, google, *, argv=None):
    from core import secrets

    monkeypatch.setattr(secrets, "backend_name", lambda: "file")
    answers = iter(["client-123.apps.googleusercontent.com", "GOCSPX-SECRETCLIENT"])
    asked, printed, slept = [], [], []

    def ask(prompt):
        asked.append(prompt)
        return next(answers)

    from hosted import youtube_connect

    old = os.umask(0o022)
    os.umask(old)
    try:
        code = youtube_connect.main(["--data-dir", str(tmp_path), *(argv or [])], http=google, ask=ask,
                                    out=printed.append, sleep=slept.append, clock=lambda: len(slept))
    finally:
        os.umask(old)  # main() sets the CLI's own umask; the test process keeps its own
    return code, asked, printed, slept


def test_device_sign_in_saves_the_channel_and_prints_no_secret(tmp_path, monkeypatch):
    from core import secrets
    from core.state import StateDB
    from hosted import youtube
    from publish.youtube_shorts import CLIENT_SECRET, token_name_for
    from server import youtube_service as service

    google = FakeGoogle([(428, {"error": "authorization_pending"}), (403, {"error": "slow_down"}), TOKEN_OK])
    code, asked, printed, slept = _run_connect(tmp_path, monkeypatch, google)
    assert code == 0, printed
    # Google's device flow: the youtube scope, the device grant, slow_down adds 5 s.
    device = google.calls[0]
    assert device[1] == "https://oauth2.googleapis.com/device/code"
    assert device[2] == {"client_id": "client-123.apps.googleusercontent.com", "scope": FULL}
    polls = [c for c in google.calls if c[1] == "https://oauth2.googleapis.com/token"]
    assert len(polls) == 3
    assert polls[0][2]["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
    assert polls[0][2]["device_code"] == "DEV"
    assert slept == [5, 5, 10]
    # The page shows the address and the code, and the channel's title.
    out = "\n".join(printed)
    assert "https://www.google.com/device" in out and "ABCD-EFGH" in out and "Test Channel" in out
    for secret in ("SECRETACCESS", "SECRETREFRESH", "SECRETCLIENT"):
        assert secret not in out
    assert all("secret" not in p.lower() or "client secret" in p.lower() for p in asked)
    # Saved in the engine's store, and posting is on and public.
    token = secrets.load(tmp_path, token_name_for(CHANNEL["id"]))
    assert token["refresh_token"] == "1//SECRETREFRESH" and token["scopes"] == [FULL]
    assert secrets.load(tmp_path, CLIENT_SECRET)["installed"]["client_id"].startswith("client-123")
    d = StateDB(tmp_path / "state.db")
    try:
        settings = service.load_settings(d)
        assert settings["enabled"] is True and settings["privacy"] == "public"
        assert service.default_channel_id(d) == CHANNEL["id"]
        ends = youtube.sign_in_expires_at(d)
        assert ends and (datetime.fromisoformat(ends.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days in (6, 7)
    finally:
        d.close()


def test_device_sign_in_in_production_has_no_end(tmp_path, monkeypatch):
    from core.state import StateDB
    from hosted import youtube

    code, *_ = _run_connect(tmp_path, monkeypatch, FakeGoogle([TOKEN_OK]), argv=["--production"])
    assert code == 0
    d = StateDB(tmp_path / "state.db")
    try:
        assert youtube.sign_in_expires_at(d) is None
    finally:
        d.close()


def test_the_saved_files_are_the_engines_alone(tmp_path, monkeypatch):
    from hosted import youtube_connect

    masks, modes = [], {}
    real_umask, real_chmod = os.umask, os.chmod

    def chmod(path, mode, *a, **k):
        modes[Path(path).name] = mode
        return real_chmod(path, mode, *a, **k)

    def umask(mask):
        masks.append(mask)
        return real_umask(mask)

    monkeypatch.setattr(youtube_connect.os, "umask", umask)
    monkeypatch.setattr(os, "chmod", chmod)
    code, *_ = _run_connect(tmp_path, monkeypatch, FakeGoogle([TOKEN_OK]))
    assert code == 0
    assert 0o077 in masks
    assert modes["credentials"] == 0o700
    token_files = [n for n in modes if n.endswith(".secret.json")]
    assert token_files and all(modes[n] == 0o600 for n in token_files)
    if os.name == "posix":
        for f in (tmp_path / "credentials").iterdir():
            assert f.stat().st_mode & 0o077 == 0, f


@pytest.mark.parametrize("answer,words", [
    ((403, {"error": "access_denied"}), "not allowed"),
    ((400, {"error": "expired_token"}), "expired"),
    ((400, {"error": "invalid_grant"}), "expired"),
    ((401, {"error": "invalid_client"}), "client ID and secret"),
])
def test_device_sign_in_failures_save_nothing(tmp_path, monkeypatch, answer, words):
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, FakeGoogle([answer]))
    assert code == 1
    assert printed[-1].startswith("Nothing was saved:") and words in printed[-1]
    assert not (tmp_path / "credentials").exists() or not any((tmp_path / "credentials").iterdir())


def test_device_sign_in_wrong_client_type(tmp_path, monkeypatch):
    google = FakeGoogle([], device=(401, {"error": "invalid_client"}))
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, google)
    assert code == 1 and "TVs and Limited Input devices" in printed[-1]


def test_device_sign_in_without_a_channel_or_the_api(tmp_path, monkeypatch):
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, FakeGoogle([TOKEN_OK], channel=(200, {"items": []})))
    assert code == 1 and "no YouTube channel" in printed[-1]
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, FakeGoogle([TOKEN_OK], channel=(403, {})))
    assert code == 1 and "YouTube Data API v3" in printed[-1]


def test_device_sign_in_needs_the_upload_scope(tmp_path, monkeypatch):
    narrow = (200, {**TOKEN_OK[1], "scope": "https://www.googleapis.com/auth/youtube.readonly"})
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, FakeGoogle([narrow]))
    assert code == 1 and "uploading" in printed[-1]


def test_device_sign_in_gives_up_when_the_code_runs_out(tmp_path, monkeypatch):
    pending = [(428, {"error": "authorization_pending"})] * 400
    google = FakeGoogle(pending, device=(200, {"device_code": "DEV", "user_code": "X",
                                               "verification_url": "https://www.google.com/device",
                                               "expires_in": 3, "interval": 1}))
    code, _, printed, _ = _run_connect(tmp_path, monkeypatch, google)
    assert code == 1 and "expired" in printed[-1]


# ---- the deploy scripts -----------------------------------------------------------


def _bash():
    bash = shutil.which("bash")
    if not bash or "system32" in bash.lower():
        pytest.skip("no bash here")
    return bash


def test_youtube_connect_script_parses_and_runs_as_the_engine():
    raw = (DEPLOY / "youtube-connect.sh").read_bytes()
    assert b"\r" not in raw
    text = raw.decode()
    r = subprocess.run([_bash(), "-n", str(DEPLOY / "youtube-connect.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert 'sudo -u "$ENGINE_USER"' in text and "ENGINE_USER=ckengine" in text
    assert "-m hosted.youtube_connect" in text
    assert "set +x" in text and not re.search(r"^\s*set -x", text, re.M)
    assert "echo" not in text  # the secret is typed into Python's hidden prompt, never through the shell


def test_owner_setup_no_longer_needs_a_woopsocial_key():
    text = (DEPLOY / "owner-setup.sh").read_text(encoding="utf-8")
    assert "was empty" not in text
    assert "press Enter to skip" in text
    assert "youtube-connect.sh" in text
    # A skipped key keeps the old line; a given one replaces it.
    assert "grep -v -E '^CK_OWNER_PASSPHRASE=' \"$ENV_FILE\"" in text


def test_owner_setup_skips_the_key_on_enter(tmp_path):
    """Runs the script's key step with an empty answer, with the root, env
    file and systemctl parts replaced by stand-ins."""
    bash = _bash()
    text = (DEPLOY / "owner-setup.sh").read_text(encoding="utf-8")
    env_file = tmp_path / "ck.env"
    env_file.write_text("CK_INTERNAL_NOTE=\nWOOPSOCIAL_API_KEY='oldkey'\n", encoding="utf-8")
    text = text.replace("ENV_FILE=/etc/clips-kitty-fire-kitty.env", f"ENV_FILE='{env_file.as_posix()}'")
    text = text.replace('[ "$(id -u)" = 0 ] ||', "true ||")
    text = text.replace("chown root:root", "true").replace("systemctl restart", "true")
    script = tmp_path / "owner-setup.sh"
    script.write_bytes(text.encode())
    r = subprocess.run([bash, str(script)], input=b"passphrase-long-1\npassphrase-long-1\n\n",
                       capture_output=True)
    assert r.returncode == 0, r.stderr
    saved = env_file.read_text(encoding="utf-8")
    assert "CK_OWNER_PASSPHRASE='passphrase-long-1'" in saved
    assert "WOOPSOCIAL_API_KEY='oldkey'" in saved and saved.count("WOOPSOCIAL_API_KEY") == 1
    assert b"passphrase-long-1" not in r.stdout + r.stderr


def test_hosted_setup_has_a_connect_youtube_step():
    text = (ROOT / "docs" / "HOSTED-SETUP.md").read_text(encoding="utf-8")
    step = text[text.index("### 7b. Connect YouTube"):]
    step = step[:step.index("\n### ", 5)]
    for want in ("YouTube Data API v3", "External", "Testing", "Test users", FULL,
                 "TVs and Limited Input devices", "sudo bash deploy/youtube-connect.sh", "7 days"):
        assert want in step, want
    assert "woopsocial.com" not in text.lower() and "affiliate" not in text.lower()
    assert "\u2014" not in step


def test_judge_facing_text_says_straight_to_youtube():
    for rel in ("README.md", "docs/BUILT-NOV-11-30.md", "docs/HYBRID.md", "docs/HOSTED-SETUP.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        if rel == "README.md":
            text = text[:text.index("\n---\n")]  # the Clips Kitty Fire Kitty part
        assert "YouTube's own API" in text, rel
        assert "social media scheduling account" not in text, rel


# ---- review fixes (fix:yt-polish) -------------------------------------------------


def _finish(h, clip, status, error=""):
    d = h.db()
    try:
        job = d.add_publish_job(clip, "{}", video_id="local_aaaaaaaaaaaa", start_s=0, end_s=10)
        d.finish_publish_job(job, status, error=error)
    finally:
        d.close()


def _ready(h):
    from hosted import youtube

    d = h.db()
    try:
        return youtube.readiness(d, youtube.current_status(d))
    finally:
        d.close()


def test_a_later_good_upload_or_a_network_error_clears_sign_in_again(hosted):  # noqa: F811
    from hosted import youtube
    from publish.youtube_shorts import NETWORK_MESSAGE

    _connect(hosted)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    _finish(hosted, clip, "failed", youtube.SIGN_IN_AGAIN)
    assert _ready(hosted) == (False, youtube.SIGN_IN_AGAIN)
    # The newest finished job is what counts: one that went through clears it.
    _finish(hosted, clip, "done")
    assert _ready(hosted) == (True, "")
    # A network error is not a sign-in failure.
    _finish(hosted, clip, "failed", youtube.SIGN_IN_AGAIN)
    _finish(hosted, clip, "failed", NETWORK_MESSAGE)
    assert _ready(hosted) == (True, "")


def test_a_refresh_that_cannot_reach_google_is_not_an_expired_sign_in(tmp_path, monkeypatch):
    pytest.importorskip("google.oauth2.credentials")
    from google.auth import exceptions
    from google.oauth2.credentials import Credentials

    from core import secrets
    from publish import youtube_shorts
    from publish.errors import AuthRequired, PublishError
    from publish.youtube_shorts import NETWORK_MESSAGE, YouTubeShortsPublisher, token_name_for

    monkeypatch.setattr(secrets, "backend_name", lambda: "file")
    secrets.save(tmp_path, token_name_for("UC1"), {
        "token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s",
        "token_uri": "https://oauth2.googleapis.com/token", "scopes": [FULL],
        "expiry": "2000-01-01T00:00:00Z"})
    publisher = YouTubeShortsPublisher(data_dir=tmp_path, channel_id="UC1")

    def offline(self, request):
        raise exceptions.TransportError("connection reset")
    monkeypatch.setattr(Credentials, "refresh", offline)
    with pytest.raises(PublishError) as e:
        publisher.credentials()
    assert not isinstance(e.value, AuthRequired) and e.value.message == NETWORK_MESSAGE

    def refused(self, request):
        raise exceptions.RefreshError("invalid_grant")
    monkeypatch.setattr(Credentials, "refresh", refused)
    with pytest.raises(AuthRequired) as e:
        publisher.credentials()
    assert e.value.message == youtube_shorts.EXPIRED_MESSAGE


def test_visitors_still_get_the_plan_card_after_the_sign_in_ends(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube

    _connect(hosted, expires_in_days=-1)
    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    # A visitor's preview still shows the card.
    r = hosted.client.post("/publish/plan", json={"clip_ids": [clip]}, headers=hdr())
    assert r.status_code == 200, r.text
    assert [i["clip_id"] for i in r.json()["items"]] == [clip]
    # The owner hears the plain words, and execute stays strict.
    r = hosted.client.post("/publish/plan", json={"clip_ids": [clip]}, headers=hdr(**owner))
    assert r.status_code == 409 and r.json()["detail"] == youtube.SIGN_IN_AGAIN
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(**owner))
    assert r.status_code == 409 and r.json()["detail"] == youtube.SIGN_IN_AGAIN
    assert _jobs(hosted) == []


def test_visitors_get_the_plan_card_when_the_channel_is_gone(hosted, monkeypatch):  # noqa: F811
    from hosted import youtube
    from server import youtube_service as service

    _connect(hosted)
    d = hosted.db()
    try:
        service.remove_account(d, CHANNEL["id"])
    finally:
        d.close()
    owner = _owner(hosted, monkeypatch)
    (clip,) = hosted.video(A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/publish/plan", json={"clip_ids": [clip]}, headers=hdr())
    assert r.status_code == 200, r.text
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clip}]}, headers=hdr(**owner))
    assert r.status_code == 409 and r.json()["detail"] == youtube.CONNECT_FIRST


def test_the_hourly_cap_counts_all_or_none_at_once(monkeypatch):
    from hosted import limits

    limits.reset()
    monkeypatch.setenv("CK_LIMIT_OWNER_UPLOAD", "3")
    try:
        assert limits.take("owner_upload", "owner", 2) is True
        assert limits.room("owner_upload", "owner") == 1
        assert limits.take("owner_upload", "owner", 2) is False
        assert limits.room("owner_upload", "owner") == 1
        assert limits.take("owner_upload", "owner", 1) is True
        assert limits.room("owner_upload", "owner") == 0
    finally:
        limits.reset()


def test_the_hourly_cap_is_taken_before_the_uploads_start(hosted, monkeypatch):  # noqa: F811
    from hosted import limits, youtube

    monkeypatch.setenv("CK_LIMIT_OWNER_UPLOAD", "2")
    _connect(hosted)
    owner = _owner(hosted, monkeypatch)
    clips = _clips(hosted, A, "local_aaaaaaaaaaaa", 3)
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": c} for c in clips[:2]]},
                           headers=hdr(**owner))
    assert r.status_code == 200
    assert limits.room("owner_upload", "owner") == 0  # counted once, not twice
    r = hosted.client.post("/publish/plan/execute", json={"items": [{"clip_id": clips[2]}]}, headers=hdr(**owner))
    assert r.status_code == 429 and r.json()["detail"] == youtube.TOO_MANY_UPLOADS
    src = (ROOT / "hosted" / "guard.py").read_text(encoding="utf-8")
    assert 'limits.hit("owner_upload"' not in src and 'limits.take("owner_upload"' in src


def test_publish_status_reports_a_failed_last_job(monkeypatch):
    from server import mcp

    answers = {"/clips/7/publish": {"upload": None, "job": None,
                                    "last_job": {"status": "failed", "error": "Sign in again: it ended."}}}
    monkeypatch.setattr(mcp, "_request", lambda method, path, body=None, timeout=60.0: answers[path])
    assert mcp._publish_status({"clip_id": 7}) == "Clip 7: failed (Sign in again: it ended.)"
    answers["/clips/7/publish"] = {"upload": None, "job": None, "last_job": None}
    assert mcp._publish_status({"clip_id": 7}) == "Clip 7 has not been published."


def test_the_web_click_words_name_only_publish_plan():
    pytest.importorskip("fastapi")
    from hosted import mcp_http

    assert mcp_http.NEEDS_CLICK == ("Not done: posting needs the owner's click on the plan card. "
                                    "Call publish_plan with the clip ids so the card shows, and tell the person.")
    assert "schedule_clips_plan" not in mcp_http.NEEDS_CLICK


def test_private_lock_wording_is_current_everywhere():
    stale = ("locks every video uploaded through it to private", "free API audit, YouTube locks",
             "free audit, YouTube locks", "has its uploads locked private", "had its upload locked to private",
             "has not passed its free compliance audit")
    # The desktop app's posting guide lives in the Clips Kitty repository's
    # README; this repository's README is Clips Kitty Fire Kitty's, which says
    # none of the stale wording.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for words in stale:
        assert words not in readme, ("README.md", words)
    for rel in ("KNOWN-ISSUES.md", "server/publisher.py", "core/state.py",
                "ui/src/renderer/src/components/YouTubeCard.tsx", "ui/src/renderer/src/components/YouTubePanel.tsx"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for words in stale:
            assert words not in text, (rel, words)
        assert "2 November 2026" in text, rel


def _connect_again(tmp_path, monkeypatch, typed, google):
    from core import secrets
    from hosted import youtube_connect

    monkeypatch.setattr(secrets, "backend_name", lambda: "file")
    answers, printed = iter(typed), []
    old = os.umask(0o022)
    os.umask(old)
    try:
        code = youtube_connect.main(["--data-dir", str(tmp_path)], http=google, ask=lambda p: next(answers),
                                    out=printed.append, sleep=lambda s: None, clock=lambda: 0)
    finally:
        os.umask(old)
    return code, printed


def test_a_reconnect_reuses_the_saved_client_on_enter(tmp_path, monkeypatch):
    code, *_ = _run_connect(tmp_path, monkeypatch, FakeGoogle([TOKEN_OK]))
    assert code == 0
    google = FakeGoogle([TOKEN_OK])
    code, printed = _connect_again(tmp_path, monkeypatch, [""], google)
    assert code == 0, printed
    assert "Press Enter to reuse the saved client, or paste a new client ID." in printed
    device = next(c for c in google.calls if c[1].endswith("/device/code"))
    assert device[2]["client_id"] == "client-123.apps.googleusercontent.com"
    token = next(c for c in google.calls if c[1].endswith("/token"))
    assert token[2]["client_secret"] == "GOCSPX-SECRETCLIENT"
    assert not any("GOCSPX" in line or "SECRET" in line for line in printed)


def test_a_first_sign_in_has_no_saved_client_to_reuse(tmp_path, monkeypatch):
    code, printed = _connect_again(tmp_path, monkeypatch, [""], FakeGoogle([TOKEN_OK]))
    assert code == 1 and not any("Press Enter" in line for line in printed)


def test_a_secret_is_never_echoed_when_getpass_cannot_hide_it(tmp_path, monkeypatch):
    import getpass
    import warnings

    from core import secrets
    from hosted import youtube_connect

    monkeypatch.setattr(secrets, "backend_name", lambda: "file")

    def echoing(prompt):
        # What getpass does, before it reads, when it cannot open the terminal.
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        return "client-123.apps.googleusercontent.com"
    printed = []
    google = FakeGoogle([TOKEN_OK])
    old = os.umask(0o022)
    os.umask(old)
    try:
        code = youtube_connect.main(["--data-dir", str(tmp_path)], http=google, ask=echoing,
                                    out=printed.append, sleep=lambda s: None, clock=lambda: 0)
    finally:
        os.umask(old)
    assert code == 1
    assert printed[-1] == "Nothing was saved: Run it from an SSH terminal."
    assert google.calls == []


def test_hosted_setup_moves_to_production_before_judging():
    text = (ROOT / "docs" / "HOSTED-SETUP.md").read_text(encoding="utf-8")
    step = text[text.index("### 7b. Connect YouTube"):]
    step = step[:step.index("\n### ", 5)]
    assert "Google Group you own" in step and "the account email Google offers" in step
    assert "public or noreply address" not in step
    assert ("Before you submit: **Google Auth Platform** > **Audience** > **Publish app** (In production, free; "
            "the \"unverified app\" warning only shows to you), then run "
            "`sudo bash deploy/youtube-connect.sh --production`, so the sign-in does not end after 7 days "
            "during judging.") in step
    script = (DEPLOY / "youtube-connect.sh").read_text(encoding="utf-8")
    assert '"" | --production) ;;' in script and '-m hosted.youtube_connect "$@"' in script


def test_built_page_cites_the_existing_uploader_and_tonights_commits():
    text = (ROOT / "docs" / "BUILT-NOV-11-30.md").read_text(encoding="utf-8")
    one = text[text.index("## 1."):text.index("## 2.")]
    assert "YouTube Data API uploader" in one and "aad29ffd" in one and "June 11, 2026" in one
    assert "scheduling service" in one and "WoopSocial" not in text
    for commit in ("dae11ebc", "3284ccbc", "11a5c612", "71db9e04"):
        assert commit in text, commit
