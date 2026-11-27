"""With CLIPS_KITTY_HOSTED unset, the desktop app is exactly as before.

Clips Kitty Fire Kitty (the hosted web demo) lives behind one switch in
server/api.py create_app and two in server/jobs.py. Off, the hosted package
is never imported, no hosted route or layer is added, the desktop CORS and
TrustedHost layers keep their values, the queue starts paused as always, and
a job's `then: publish` still goes on to WoopSocial without any owner flag.
"""

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _forget_hosted(monkeypatch):
    # Put back afterwards, so later hosted tests keep the modules they hold.
    for name in [m for m in sys.modules if m == "hosted" or m.startswith("hosted.")]:
        monkeypatch.delitem(sys.modules, name)


@pytest.fixture(params=[None, "0", "true", "yes", ""])
def desktop(request, tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("yaml")
    pytest.importorskip("numpy")
    pytest.importorskip("httpx")
    pytest.importorskip("yt_dlp")
    if request.param is None:
        monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    else:
        monkeypatch.setenv("CLIPS_KITTY_HOSTED", request.param)
    _forget_hosted(monkeypatch)
    from main import BUNDLED_CONFIG, load_config
    from server.api import create_app

    settings = tmp_path / "settings.yaml"
    shutil.copy(ROOT / "config" / "settings.yaml", settings)
    config = load_config(BUNDLED_CONFIG)
    config["paths"]["data_dir"] = str(tmp_path / "data")
    app = create_app(config, settings)
    return app, config, tmp_path / "data"


def test_hosted_package_is_never_imported(desktop):
    assert not [m for m in sys.modules if m == "hosted" or m.startswith("hosted.")]


def test_no_hosted_routes(desktop):
    app, _, _ = desktop
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not [p for p in paths if p.startswith("/hosted")]
    modules = {getattr(getattr(r, "endpoint", None), "__module__", "") or "" for r in app.routes}
    assert not [m for m in modules if m == "hosted" or m.startswith("hosted.")]


def test_desktop_layers_keep_their_values(desktop):
    from starlette.middleware.cors import CORSMiddleware
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app, _, _ = desktop
    by_cls = {m.cls: m for m in app.user_middleware}
    assert not [m for m in app.user_middleware if (m.cls.__module__ or "").startswith("hosted")]
    cors = by_cls[CORSMiddleware]
    trusted = by_cls[TrustedHostMiddleware]
    cors_kwargs = getattr(cors, "kwargs", None) or getattr(cors, "options", {})
    trusted_kwargs = getattr(trusted, "kwargs", None) or getattr(trusted, "options", {})
    assert cors_kwargs["allow_origins"] == ["http://localhost:5173", "http://127.0.0.1:5173"]
    assert trusted_kwargs["allowed_hosts"] == ["127.0.0.1", "localhost"]


def test_desktop_routes_answer_as_before(desktop):
    from fastapi.testclient import TestClient

    app, _, _ = desktop
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/hosted/session").status_code == 404
    assert client.get("/branding").status_code == 200
    assert client.post("/queue/pause").status_code == 200
    assert client.post("/queue/resume").status_code == 200
    # No App Check, no visitor: the desktop API has no such layer.
    assert client.get("/videos").status_code == 200
    # An absolute URL: with a bare path TestClient sends Host testserver.
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        assert ws is not None
    # Still refuses a foreign Host, as before (DNS rebinding guard).
    assert TestClient(app, base_url="http://evil.example.com").get("/videos").status_code == 400


def test_queue_starts_paused_as_before(desktop):
    from core import queue
    from core.state import StateDB

    _, _, data = desktop
    d = StateDB(data / "state.db")
    try:
        assert queue.is_paused(d) is True
    finally:
        d.close()


def test_worker_helpers_do_nothing(desktop):
    from server import jobs

    assert jobs._hosted() is False
    assert jobs._enter_hosted_visitor({"visitor": "a" * 32}) is None
    jobs._leave_hosted_visitor(None)
    assert not [m for m in sys.modules if m == "hosted" or m.startswith("hosted.")]


def test_then_publish_still_reaches_woopsocial_without_owner(desktop, monkeypatch):
    from core.state import StateDB
    from server import woopsocial_service as service
    from server.jobs import Worker

    _, config, data = desktop
    calls = []
    monkeypatch.setattr(service, "is_enabled", lambda *a, **k: calls.append("is_enabled") or False)
    d = StateDB(data / "state.db")
    try:
        d.upsert_video("local_aaaaaaaaaaaa", title="t")
        job_id = d.add_job("process", json.dumps({"url": "local:local_aaaaaaaaaaaa",
                                                  "then": {"action": "publish"}}),
                           video_id="local_aaaaaaaaaaaa")
        job = d.get_job(job_id)
        Worker(config)._run_follow_up(d, job, json.loads(job["payload"]))
    finally:
        d.close()
    assert calls == ["is_enabled"]
