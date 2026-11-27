"""Clips Kitty Fire Kitty's `browser/gemini` backend (llm/browser_bridge.py), and the
small hosted-only lines around it: the registry branch, animations_api.llm_for,
the loopback headers in server/mcp.py and the HyperFrames render prefix.

None of these needs FastAPI: the bridge is replaced by a stand-in here, and
tests/test_hosted_bridge.py drives the real one."""

import json
import sys
import threading
import types

import pytest

from llm.base import generate_json
from llm.providers.base import LLMError


@pytest.fixture
def fake_bridge(monkeypatch):
    """A stand-in hosted.bridge: records each ask() and answers from the page."""
    calls = []
    module = types.ModuleType("hosted.bridge")
    module.answer = {"text": '{"ok": true}', "source": "on_device", "reason": "fits", "model": "nano", "ms": 14000}

    def ask(visitor, **kw):
        calls.append({"visitor": visitor, **kw})
        return dict(module.answer)

    module.ask = ask
    module.running_job = lambda visitor: 42
    module.calls = calls
    import hosted

    monkeypatch.setitem(sys.modules, "hosted.bridge", module)
    monkeypatch.setattr(hosted, "bridge", module, raising=False)
    return module


def _backend(visitor="a" * 32):
    from hosted import context
    from llm.browser_bridge import BrowserBackend

    with context.use(visitor):
        return BrowserBackend()


def _call_from(module_name: str, fn, *args):
    """Run fn(*args) from code whose module is `module_name`, as the pipeline would."""
    scope = {"__name__": module_name, "fn": fn, "args": args}
    exec("result = fn(*args)", scope)
    return scope["result"]


# ---- the registry and the backend ---------------------------------------------------


def test_registry_makes_the_browser_backend():
    from hosted import context
    from llm.registry import create_backend
    from llm.spec import is_local

    with context.use("b" * 32):
        backend = create_backend({"backend": "browser/gemini"})
    assert backend.name == "browser/gemini"
    assert backend.supports_schema is True
    assert backend.sees_images() is False
    assert backend.visitor == "b" * 32
    assert is_local("browser/gemini") is False


def test_no_visitor_is_a_plain_error(fake_bridge):
    from llm.browser_bridge import NO_PAGE, BrowserBackend

    backend = BrowserBackend()
    with pytest.raises(LLMError) as e:
        backend.generate("hello")
    assert e.value.message == NO_PAGE
    assert fake_bridge.calls == []


def test_chat_is_not_on_the_server():
    with pytest.raises(NotImplementedError):
        _backend().chat([], [])


def test_schema_is_passed_for_json(fake_bridge):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    out = _call_from("analysis.highlights", generate_json, _backend(), "pick the clips", schema)
    assert out == '{"ok": true}'
    call = fake_bridge.calls[0]
    assert call["kind"] == "json" and call["schema"] == schema
    assert call["prompt"] == "pick the clips"
    assert call["visitor"] == "a" * 32


def test_text_prompt_carries_no_schema(fake_bridge):
    _backend().generate("write html", max_tokens=900)
    call = fake_bridge.calls[0]
    assert call["kind"] == "text" and call["schema"] is None and call["max_output_tokens"] == 900


@pytest.mark.parametrize("module,label", [
    ("analysis.highlights", "Picking clips"),
    ("analysis.fusion", "Ranking clips"),
    ("analysis.intent", "Reading your request"),
    ("analysis.metadata", "Writing titles"),
    ("video.hyperframes", "Writing an animation"),
    ("creator.extractor", "Thinking"),
])
def test_purpose_label_from_the_caller(fake_bridge, module, label):
    _call_from(module, generate_json, _backend(), "p", {"type": "object"})
    assert fake_bridge.calls[0]["purpose"] == label


def test_logs_length_and_source_never_the_prompt(fake_bridge, capsys):
    _call_from("analysis.metadata", _backend().generate, "SECRET-PROMPT-TEXT " * 10)
    out = capsys.readouterr().out
    assert "SECRET-PROMPT-TEXT" not in out
    assert "Writing titles, a prompt of 190 characters" in out
    assert "Gemini answered on your device in 14 s" in out


def test_cloud_answer_is_logged_as_cloud(fake_bridge, capsys):
    fake_bridge.answer = {"text": "x", "source": "in_cloud", "reason": "too_long", "ms": 3000}
    _backend().generate("p")
    assert "Gemini answered in the cloud in 3 s: Thinking (too_long)" in capsys.readouterr().out


def test_worker_thread_backend_knows_its_job_and_video(fake_bridge):
    from core import cancel

    made = {}

    def work():
        cancel.set_active("local_abc")
        try:
            made["b"] = _backend()
        finally:
            cancel.set_active(None)

    t = threading.Thread(target=work, name="pipeline-worker")
    t.start()
    t.join()
    assert (made["b"].job_id, made["b"].video_id) == (42, "local_abc")
    # A request thread (a written animation) has no job to stop.
    other = _backend()
    assert (other.job_id, other.video_id) == (None, None)


def test_bridge_errors_come_through_as_they_are(fake_bridge):
    def ask(visitor, **kw):
        raise LLMError("network", "Stopped: closed")

    fake_bridge.ask = ask
    with pytest.raises(LLMError) as e:
        _backend().generate("p")
    assert e.value.kind == "network"


# ---- animations_api.llm_for ---------------------------------------------------------


def test_llm_for_in_hosted_mode_is_always_the_page(monkeypatch):
    pytest.importorskip("fastapi")  # server.animations_api needs it
    from hosted import context
    from llm.browser_bridge import BrowserBackend
    from server.animations_api import llm_for

    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    with context.use("c" * 32):
        backend = llm_for({"llm": {"backend": "ollama/gemma4:e4b"}}, "openrouter/google/gemma")
    assert isinstance(backend, BrowserBackend)
    assert backend.visitor == "c" * 32


def test_llm_for_off_hosted_is_unchanged(monkeypatch):
    pytest.importorskip("fastapi")  # server.animations_api needs it
    from llm.ollama_backend import OllamaBackend
    from server.animations_api import llm_for

    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    backend = llm_for({"llm": {"backend": "ollama/gemma4:e4b"}}, None)
    assert isinstance(backend, OllamaBackend)


# ---- server/mcp.py _request: the loopback headers ------------------------------------


class _Captured:
    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        outer = self

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"ok": True}).encode()

        outer.last = req
        return _Resp()


def _sent_headers(monkeypatch, visitor, api=None):
    from hosted import context
    from server import mcp

    captured = _Captured()
    monkeypatch.setattr(mcp.urllib.request, "urlopen", captured)
    if api:
        monkeypatch.setenv("CLIPS_STUDIO_API", api)
    else:
        monkeypatch.delenv("CLIPS_STUDIO_API", raising=False)
    with context.use(visitor):
        mcp._request("GET", "/videos")
    return {k.lower(): v for k, v in captured.last.header_items()}


def test_loopback_headers_when_hosted(monkeypatch):
    from hosted import context

    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    headers = _sent_headers(monkeypatch, "d" * 32)
    assert headers["x-ck-visitor"] == "d" * 32
    assert headers["x-ck-internal"] == context.INTERNAL_SECRET


def test_no_loopback_headers_on_the_desktop(monkeypatch):
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    headers = _sent_headers(monkeypatch, "d" * 32)
    assert "x-ck-visitor" not in headers and "x-ck-internal" not in headers


def test_no_loopback_headers_without_a_visitor(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    headers = _sent_headers(monkeypatch, None)
    assert "x-ck-internal" not in headers


def test_secret_never_leaves_this_pc(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    headers = _sent_headers(monkeypatch, "d" * 32, api="http://example.com:8765")
    assert "x-ck-internal" not in headers


# ---- video/hyperframes.py: the render user and the 120 s limit ------------------------


def _fake_cli(monkeypatch, tmp_path):
    from video import hyperframes as hf

    root = tmp_path / "vendor"
    script = hf.cli_script(root)
    script.parent.mkdir(parents=True)
    script.write_text("")
    monkeypatch.setattr(hf, "node_or_error", lambda: "/usr/bin/node")
    seen = {}

    def spawn(cmd, **kw):
        seen["cmd"], seen["timeout"], seen["env"] = cmd, kw.get("timeout"), kw.get("env")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(hf, "spawn", spawn)
    monkeypatch.setattr(hf, "env", lambda root=None, base=None: {
        "HYPERFRAMES_AGENT": "1", "PRODUCER_RESTRICT_PAGE_NETWORK": "true", "PATH": "/usr/bin",
        "SOMETHING_ELSE": "x"})
    return hf, root, seen


def test_desktop_render_command_is_unchanged(monkeypatch, tmp_path):
    hf, root, seen = _fake_cli(monkeypatch, tmp_path)
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    hf.run_cli(["render", "-o", str(tmp_path / "a.mov")], cwd=tmp_path, root=root, timeout=1800)
    assert seen["cmd"][0] == "/usr/bin/node"
    assert seen["timeout"] == 1800


def test_hosted_on_windows_only_limits_the_time(monkeypatch, tmp_path):
    hf, root, seen = _fake_cli(monkeypatch, tmp_path)
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.setattr(hf, "render_user", lambda: "")
    hf.run_cli(["render"], cwd=tmp_path, root=root, timeout=1800)
    assert seen["cmd"][0] == "/usr/bin/node"
    assert seen["timeout"] == hf.HOSTED_TIMEOUT_S == 120


def test_hosted_render_runs_as_ckrender(monkeypatch, tmp_path):
    hf, root, seen = _fake_cli(monkeypatch, tmp_path)
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.setenv("CLIPS_STUDIO_DATA_DIR", "/var/lib/clips-kitty-fire-kitty")
    monkeypatch.setattr(hf, "render_user", lambda: "ckrender")
    out = tmp_path / "animations" / "anim.mov"
    hf.run_cli(["render", "--format", "mov", "-o", str(out)], cwd=tmp_path, root=root, timeout=1800)
    cmd = seen["cmd"]
    assert cmd[:3] == ["sudo", "-n", "systemd-run"]
    assert "--uid=ckrender" in cmd and "--gid=ckrender" in cmd
    props = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-p"]
    assert "RuntimeMaxSec=120" in props and "ReadOnlyPaths=/" in props and "ProtectHome=yes" in props
    rw = next(p for p in props if p.startswith("ReadWritePaths="))
    assert str(tmp_path) in rw and str(out.parent) in rw
    hidden = next(p for p in props if p.startswith("InaccessiblePaths="))
    assert "/var/lib/clips-kitty-fire-kitty/secrets" in hidden and "/var/lib/clips-kitty-fire-kitty/hosted" in hidden
    envs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-E"]
    assert "HYPERFRAMES_AGENT=1" in envs and not any(e.startswith("SOMETHING_ELSE") for e in envs)
    # Their CLI itself comes last, unchanged.
    node_at = cmd.index("/usr/bin/node")
    assert cmd[node_at:] == ["/usr/bin/node", str(hf.cli_script(root)), "render", "--format", "mov", "-o", str(out)]
    assert seen["timeout"] == 120


def test_render_user_is_off_on_windows(monkeypatch):
    from video import hyperframes as hf

    if hf.os.name == "posix":
        monkeypatch.setenv("CK_RENDER_USER", "")
    assert hf.render_user() == ""
