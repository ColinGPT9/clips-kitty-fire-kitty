"""POST /hosted/run in Clips Kitty Fire Kitty's hosted engine (hosted/inputs.py, design section 4).

The job payload is built from an allow-list (focus, clip_length, layout,
gaming_layout), so
`then` and every other key are dropped; a visitor's run never posts, on the
run or on a retry (the Worker's second guard); the queue is running after
install; samples hard-link the file and copy the transcript; uploads keep to
their limits.
"""

import json
import shutil
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
A = "a" * 32
B = "b" * 32
GAMING = Path("D:/clips_research/editor-suite/blackbox/media/gaming/gaming_topleft_cam_1min.mp4")


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("yaml")
    pytest.importorskip("numpy")
    pytest.importorskip("httpx")
    pytest.importorskip("yt_dlp")
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.setenv("CK_PUBLIC_HOST", "testserver")
    monkeypatch.setenv("CK_ALLOWED_ORIGINS", "https://clips-kitty-fire-kitty.web.app")
    monkeypatch.setenv("CK_FIREBASE_PROJECT_NUMBER", "123456")
    monkeypatch.setenv("CK_FIREBASE_APP_ID", "1:123456:web:abc")
    monkeypatch.setenv("CK_MIN_FREE_GB", "0")
    monkeypatch.setenv("CK_OWNER_PASSPHRASE", "test-only-owner-words")
    monkeypatch.delenv("WOOPSOCIAL_API_KEY", raising=False)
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
    data = tmp_path / "data"
    config["paths"]["data_dir"] = str(data)
    app = create_app(config, settings)
    monkeypatch.setenv("CK_SAMPLES_FILE", str(data / "samples.json"))

    from core.state import StateDB

    class H:
        pass

    h = H()
    h.app, h.config, h.data = app, config, data
    h.client = TestClient(app, base_url="http://testserver")
    h.db = lambda: StateDB(data / "state.db")
    return h


def hdr(visitor=A, **extra):
    out = {"X-Firebase-AppCheck": "good", "X-CK-Visitor": visitor}
    out.update(extra)
    return out


def add_video(h, visitor, vid):
    from hosted import visitors

    d = h.db()
    try:
        d.upsert_video(vid, title="an upload")
        visitors.add(d, visitor, vid)
    finally:
        d.close()


def payload_of(h, job_id):
    d = h.db()
    try:
        return json.loads(d.get_job(job_id)["payload"])
    finally:
        d.close()


def owner_headers(h, visitor=A):
    r = h.client.post("/hosted/owner", json={"passphrase": "test-only-owner-words"}, headers=hdr(visitor))
    assert r.status_code == 200, r.text
    return hdr(visitor, **{"X-CK-Owner": r.json()["owner_token"]})


class WoopSpy:
    """Stands in for server.woopsocial_service: any call is recorded."""

    def __init__(self, monkeypatch):
        from server import woopsocial_service as service

        self.calls = []
        for name in ("is_enabled", "has_key"):
            monkeypatch.setattr(service, name, self._record(name))

    def _record(self, name):
        def fn(*a, **k):
            self.calls.append(name)
            return False  # "not set up": stops before any real post
        return fn


def follow_up(h, job_id):
    from server.jobs import Worker

    d = h.db()
    try:
        job = d.get_job(job_id)
        Worker(h.config)._run_follow_up(d, job, json.loads(job["payload"]))
    finally:
        d.close()


# ---- the payload ---------------------------------------------------------------


def test_queue_is_running_after_install(hosted):
    from core import queue

    d = hosted.db()
    try:
        assert queue.is_paused(d) is False
    finally:
        d.close()


def test_only_the_allow_listed_options_are_copied(hosted):
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=hdr(), json={
        "source": "upload:local_aaaaaaaaaaaa",
        "options": {
            "focus": "  the   bank robbery  " + "x" * 400, "clip_length": "long", "layout": "gaming",
            "then": {"action": "publish", "platforms": ["youtube"]}, "folder": "C:/x",
            "output_dir": "/etc", "branding_id": 4, "sports": {"sport": "soccer"}, "remote": True,
            "owner": True, "visitor": B, "url": "https://www.youtube.com/watch?v=x",
        },
    })
    assert r.status_code == 200, r.text
    payload = payload_of(hosted, r.json()["job_id"])
    assert set(payload) == {"url", "force", "visitor", "focus", "long_clips", "gaming", "gaming_layout"}
    assert payload["url"] == "local:local_aaaaaaaaaaaa"
    assert payload["visitor"] == A
    assert payload["focus"].startswith("the bank robbery x") and len(payload["focus"]) == 300


BLURRED = {"preset": "blurred", "cam": None, "by": "user", "panels": []}


def test_defaults_are_a_gaming_run_with_the_blurred_layout(hosted):
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa"})
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"]) == {"url": "local:local_aaaaaaaaaaaa", "force": True, "visitor": A,
                                                      "gaming": True, "gaming_layout": BLURRED}


@pytest.mark.parametrize("options", [{"clip_length": "medium"}, {"layout": "soccer"}])
def test_unknown_choices_are_refused_without_costing_a_run(hosted, options):
    from hosted import limits

    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa",
                                                               "options": options})
    assert r.status_code == 400
    assert limits.peek("run_visitor", A)
    assert len(limits._hits.get(("run_visitor", A), ())) == 0


@pytest.mark.parametrize("source", ["https://www.youtube.com/watch?v=x", "local:local_aaaaaaaaaaaa", "", "upload:"])
def test_links_and_other_sources_are_refused(hosted, source):
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": source})
    assert r.status_code == 403
    assert r.json()["detail"] == "The web demo can't download videos. Upload a file or use the sample."


def test_someone_elses_upload_is_404(hosted):
    add_video(hosted, B, "local_bbbbbbbbbbbb")
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_bbbbbbbbbbbb"})
    assert r.status_code == 404


# ---- a visitor's run never posts ----------------------------------------------


def test_then_is_dropped_and_woopsocial_is_never_called(hosted, monkeypatch):
    spy = WoopSpy(monkeypatch)
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=hdr(), json={
        "source": "upload:local_aaaaaaaaaaaa", "options": {"then": {"action": "publish"}}})
    job_id = r.json()["job_id"]
    assert "then" not in payload_of(hosted, job_id)
    follow_up(hosted, job_id)
    assert spy.calls == []


def test_a_retry_of_a_stored_then_never_posts(hosted, monkeypatch):
    """Even a payload that somehow carries `then` (an old row, a bug) posts
    nothing for a visitor: the Worker checks `owner` too."""
    from hosted import visitors

    spy = WoopSpy(monkeypatch)
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    d = hosted.db()
    try:
        job_id = d.add_job("process", json.dumps({"url": "local:local_aaaaaaaaaaaa", "visitor": A,
                                                  "then": {"action": "publish"}}),
                           video_id="local_aaaaaaaaaaaa")
        d.conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job_id,))
        d.conn.commit()
        visitors.add(d, A, "local_aaaaaaaaaaaa", job_id)
    finally:
        d.close()
    follow_up(hosted, job_id)
    r = hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr())
    assert r.status_code == 200, r.text
    d = hosted.db()
    try:
        newest = d.conn.execute("SELECT MAX(id) FROM jobs").fetchone()[0]
    finally:
        d.close()
    follow_up(hosted, newest)
    assert spy.calls == []


def test_the_owners_run_may_post(hosted, monkeypatch):
    """The positive control: with a valid X-CK-Owner the payload says owner,
    and the Worker goes on to WoopSocial (the spy says it is not set up)."""
    spy = WoopSpy(monkeypatch)
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=owner_headers(hosted), json={
        "source": "upload:local_aaaaaaaaaaaa"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    payload = payload_of(hosted, job_id)
    assert payload["owner"] is True and "then" not in payload
    d = hosted.db()
    try:
        payload["then"] = {"action": "publish"}
        d.conn.execute("UPDATE jobs SET payload = ? WHERE id = ?", (json.dumps(payload), job_id))
        d.conn.commit()
    finally:
        d.close()
    follow_up(hosted, job_id)
    assert spy.calls == ["is_enabled"]


def test_a_wrong_owner_token_is_not_the_owner(hosted):
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = hosted.client.post("/hosted/run", headers=hdr(**{"X-CK-Owner": "9999999999.forged"}),
                           json={"source": "upload:local_aaaaaaaaaaaa"})
    assert r.status_code == 200
    assert "owner" not in payload_of(hosted, r.json()["job_id"])


def test_owner_token_is_tied_to_its_visitor(hosted):
    token = owner_headers(hosted, A)["X-CK-Owner"]
    add_video(hosted, B, "local_bbbbbbbbbbbb")
    r = hosted.client.post("/hosted/run", headers=hdr(B, **{"X-CK-Owner": token}),
                           json={"source": "upload:local_bbbbbbbbbbbb"})
    assert "owner" not in payload_of(hosted, r.json()["job_id"])


# ---- limits ----------------------------------------------------------------------


def test_one_job_in_line_per_visitor(hosted):
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    add_video(hosted, A, "local_aaaaaaaaaaab")
    assert hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa"}).status_code == 200
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaab"})
    assert r.status_code == 409


def test_runs_per_day_per_visitor(hosted, monkeypatch):
    monkeypatch.setenv("CK_LIMIT_RUN_VISITOR", "1")
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    first = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa"})
    d = hosted.db()
    try:
        d.conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (first.json()["job_id"],))
        d.conn.commit()
    finally:
        d.close()
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa"})
    assert r.status_code == 429


def test_busy_when_too_many_wait(hosted, monkeypatch):
    monkeypatch.setenv("CK_MAX_WAITING", "1")
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    add_video(hosted, B, "local_bbbbbbbbbbbb")
    assert hosted.client.post("/hosted/run", headers=hdr(), json={"source": "upload:local_aaaaaaaaaaaa"}).status_code == 200
    r = hosted.client.post("/hosted/run", headers=hdr(B), json={"source": "upload:local_bbbbbbbbbbbb"})
    assert r.status_code == 503
    assert r.json()["detail"].startswith("The demo is busy.")


# ---- samples -------------------------------------------------------------------


def write_sample(h, *, transcript=True, source="browser/gemini-test"):
    src = h.data / "samples" / "demo.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"\x00" * 1024)
    entry = {"name": "demo", "title": "The demo sample", "file": "samples/demo.mp4", "seconds": 600,
             "credit_text": "Sample by someone, CC BY", "credit_url": "https://example.com/v", "licence": "CC BY"}
    if transcript:
        t = h.data / "samples" / "demo.transcript.json"
        t.write_text(json.dumps({"source": source, "segments": [{"start": 0, "end": 1, "text": "hi"}]}), encoding="utf-8")
        entry["transcript"] = "samples/demo.transcript.json"
    (h.data / "samples.json").write_text(json.dumps({"samples": [entry]}), encoding="utf-8")
    return src


@pytest.mark.parametrize("source", ["faster-whisper/small", "", None])
def test_a_sample_transcript_not_made_through_the_page_is_not_copied(hosted, source):
    write_sample(hosted, source=source)
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "sample:demo", "options": {}})
    assert r.status_code == 200, r.text
    assert (hosted.data / "downloads" / f"{r.json()['video_id']}.mp4").is_file()
    assert not (hosted.data / "transcripts" / f"{r.json()['video_id']}.json").exists()


def test_sample_run_links_the_file_and_copies_the_transcript(hosted):
    src = write_sample(hosted)
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "sample:demo",
                                                               "options": {"focus": "the heist"}})
    assert r.status_code == 200, r.text
    vid = r.json()["video_id"]
    assert vid.startswith("local_") and vid != "local_demo"
    linked = hosted.data / "downloads" / f"{vid}.mp4"
    assert linked.is_file() and linked.stat().st_size == src.stat().st_size
    copied = hosted.data / "transcripts" / f"{vid}.json"
    assert json.loads(copied.read_text(encoding="utf-8"))["segments"][0]["text"] == "hi"
    payload = payload_of(hosted, r.json()["job_id"])
    assert payload == {"url": f"local:{vid}", "force": True, "visitor": A, "focus": "the heist",
                       "gaming": True, "gaming_layout": BLURRED}
    from hosted import visitors

    d = hosted.db()
    try:
        assert visitors.owns_video(d, A, vid)
        assert not visitors.owns_video(d, B, vid)
    finally:
        d.close()


def test_session_lists_samples_without_paths(hosted):
    write_sample(hosted)
    samples = hosted.client.get("/hosted/session", headers=hdr()).json()["samples"]
    assert samples == [{"name": "demo", "title": "The demo sample", "credit_text": "Sample by someone, CC BY",
                        "credit_url": "https://example.com/v", "licence": "CC BY", "seconds": 600}]


def test_unknown_sample_is_404(hosted):
    write_sample(hosted)
    assert hosted.client.post("/hosted/run", headers=hdr(), json={"source": "sample:other"}).status_code == 404


def test_samples_example_has_the_shape():
    raw = json.loads((ROOT / "deploy" / "samples.example.json").read_text(encoding="utf-8"))
    entries = raw["samples"] if isinstance(raw, dict) else raw
    assert entries
    for e in entries:
        assert {"name", "title", "file", "credit_text", "credit_url", "licence"} <= set(e)
        assert e["licence"] == "CC BY"


# ---- uploads -------------------------------------------------------------------


def test_upload_needs_a_video_suffix(hosted):
    r = hosted.client.put("/hosted/upload?name=notes.txt", headers=hdr(), content=b"hello")
    assert r.status_code == 400


def test_upload_over_the_cap_is_refused(hosted, monkeypatch):
    monkeypatch.setenv("CK_UPLOAD_MAX_MB", "1")
    r = hosted.client.put("/hosted/upload?name=big.mp4", headers=hdr(), content=b"\x00" * (1024 * 1024 + 10))
    assert r.status_code == 413
    assert not any((hosted.data / "hosted" / A).glob("*"))


def test_not_a_video_is_refused(hosted):
    r = hosted.client.put("/hosted/upload?name=fake.mp4", headers=hdr(), content=b"\x00" * 2048)
    assert r.status_code == 400
    assert r.json()["detail"] == "That file doesn't look like a video."


def test_uploads_per_day_per_ip(hosted, monkeypatch):
    from hosted import inputs

    monkeypatch.setenv("CK_LIMIT_UPLOAD_IP", "1")
    # A refused file (not a video) costs no upload.
    r = hosted.client.put("/hosted/upload?name=a.mp4", headers=hdr(), content=b"\x00" * 16)
    assert r.status_code == 400
    monkeypatch.setattr(inputs, "_import", lambda raw, visitor, title: "local_aaaaaaaaaaaa")
    r = hosted.client.put("/hosted/upload?name=b.mp4", headers=hdr(B), content=b"\x00" * 16)
    assert r.status_code == 200, r.text
    r = hosted.client.put("/hosted/upload?name=c.mp4", headers=hdr(), content=b"\x00" * 16)
    assert r.status_code == 429


@pytest.mark.skipif(not GAMING.is_file(), reason="the 1-minute gaming test file is not on this PC")
def test_a_real_upload_imports_and_is_owned(hosted):
    pytest.importorskip("cv2")
    r = hosted.client.put("/hosted/upload?name=gaming.mp4", headers=hdr(), content=GAMING.read_bytes())
    assert r.status_code == 200, r.text
    vid = r.json()["video_id"]
    assert (hosted.data / "downloads" / f"{vid}.mp4").is_file()
    assert not any((hosted.data / "hosted" / A).glob("*"))  # the raw upload is not kept
    from hosted import visitors

    d = hosted.db()
    try:
        assert visitors.owns_video(d, A, vid)
    finally:
        d.close()


def test_a_too_long_upload_is_refused(hosted, monkeypatch):
    if not GAMING.is_file():
        pytest.skip("the 1-minute gaming test file is not on this PC")
    monkeypatch.setenv("CK_UPLOAD_MAX_SECONDS", "5")  # the "1-minute" file is about 14 s
    r = hosted.client.put("/hosted/upload?name=gaming.mp4", headers=hdr(), content=GAMING.read_bytes())
    assert r.status_code == 400
    assert "longer than" in r.json()["detail"]


def test_an_upload_whose_header_lies_about_its_length_is_refused(hosted, monkeypatch):
    """The container header said 5 s, the file holds more: the imported copy's
    own length is checked, and the copy is not kept."""
    if not GAMING.is_file():
        pytest.skip("the 1-minute gaming test file is not on this PC")
    from hosted import inputs

    monkeypatch.setenv("CK_UPLOAD_MAX_SECONDS", "5")
    real_probe = inputs._probe
    monkeypatch.setattr(inputs, "_probe", lambda path: (real_probe(path)[0], 5.0))
    r = hosted.client.put("/hosted/upload?name=gaming.mp4", headers=hdr(), content=GAMING.read_bytes())
    assert r.status_code == 400, r.text
    assert "longer than" in r.json()["detail"]
    assert not any((hosted.data / "downloads").glob("*.mp4"))


# ---- the 24 h clean-up -----------------------------------------------------------


def _backdate(h, vid, hours=25):
    d = h.db()
    try:
        d.conn.execute("UPDATE hosted_owners SET created_at = ? WHERE video_id = ?",
                       (time.time() - hours * 3600, vid))
        d.conn.commit()
    finally:
        d.close()


def test_cleanup_deletes_an_old_sample_run_with_its_copied_transcript(hosted):
    from hosted import cleanup, visitors

    src = write_sample(hosted)
    r = hosted.client.post("/hosted/run", headers=hdr(), json={"source": "sample:demo"})
    vid, job_id = r.json()["video_id"], r.json()["job_id"]
    d = hosted.db()
    try:
        d.conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
        d.conn.commit()
    finally:
        d.close()
    folder = hosted.data / "hosted" / A
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "left-over.part").write_bytes(b"x")
    transcript = hosted.data / "transcripts" / f"{vid}.json"
    assert transcript.is_file()

    assert cleanup.run_once(hosted.app, db=hosted.db, data_dir=hosted.data) == []  # too new
    _backdate(hosted, vid)
    assert cleanup.run_once(hosted.app, db=hosted.db, data_dir=hosted.data) == [vid]

    assert not transcript.exists()
    assert not (hosted.data / "downloads" / f"{vid}.mp4").exists()
    assert not folder.exists()
    assert src.is_file()  # the sample itself stays (it was hard-linked, not moved)
    d = hosted.db()
    try:
        assert d.conn.execute("SELECT COUNT(*) FROM videos WHERE video_id = ?", (vid,)).fetchone()[0] == 0
        assert d.conn.execute("SELECT COUNT(*) FROM jobs WHERE video_id = ?", (vid,)).fetchone()[0] == 0
        assert visitors.visitor_videos(d, A) == []
    finally:
        d.close()


def test_cleanup_keeps_the_public_example(hosted, monkeypatch):
    from hosted import cleanup

    monkeypatch.setenv("CK_PUBLIC_VIDEO_IDS", "local_public00001")
    add_video(hosted, A, "local_public00001")
    _backdate(hosted, "local_public00001", hours=24 * 30)
    assert cleanup.run_once(hosted.app, db=hosted.db, data_dir=hosted.data) == []
    d = hosted.db()
    try:
        assert d.conn.execute("SELECT COUNT(*) FROM videos WHERE video_id = 'local_public00001'").fetchone()[0] == 1
    finally:
        d.close()


# ---- the line's wait ---------------------------------------------------------------


def test_the_wait_uses_the_demo_guess_before_any_run_has_finished(tmp_path):
    pytest.importorskip("fastapi")
    from core.state import StateDB
    from hosted import session

    d = StateDB(tmp_path / "state.db")
    try:
        d.add_job("process", json.dumps({"url": "local:a"}), video_id="local_aaaaaaaaaaaa")
        second = d.add_job("process", json.dumps({"url": "local:b"}), video_id="local_bbbbbbbbbbbb")
        place = session._place(d, second)
    finally:
        d.close()
    assert place["position"] == 2
    # One run ahead at the demo's guess (5 minutes), not the desktop's hour.
    assert place["minutes"] == round(session.SECONDS_PER_RUN_GUESS / 60)
