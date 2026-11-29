"""Clips Kitty Fire Kitty's page modules (ui/src/renderer/src/hosted), the hosted web build.

The TypeScript tests in hosted/__tests__ run under Node through
ui/scripts/test-hosted.mjs (esbuild bundles each one). This file runs them
with the rest of the suite, and checks what the page copies from Python is
still what Python says: the pipeline's JSON schemas, the web demo's tool
schemas, and the AI Chat rules from server/agent.py.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
SRC = UI / "src" / "renderer" / "src"
HOSTED = SRC / "hosted"
FIXTURES = HOSTED / "__tests__"

# The tools the web demo offers (design section 3; hosted/mcp_http.py OFFERED_TOOLS).
OFFERED = {
    "list_videos", "list_clips", "job_status", "queue_status", "queue_video", "clip_captions",
    "set_clip_text", "clip_posts", "publish_status", "youtube_status", "publish_plan",
}


def test_hosted_page_modules_under_node(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node isn't available")
    for package in ("esbuild", "firebase", "@modelcontextprotocol/client"):
        if not (UI / "node_modules" / package / "package.json").exists():
            pytest.skip(f"ui/node_modules has no {package} (run npm ci in ui)")
    r = subprocess.run(
        [node, str(UI / "scripts" / "test-hosted.mjs"), str(tmp_path)],
        cwd=UI, capture_output=True, text=True, encoding="utf-8", timeout=600,
    )
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "FAILED" not in r.stdout
    assert "all " in r.stdout and " test files passed" in r.stdout


def test_pipeline_schema_fixture_is_the_live_one():
    highlights = pytest.importorskip("analysis.highlights")
    fusion = pytest.importorskip("analysis.fusion")
    intent = pytest.importorskip("analysis.intent")
    metadata = pytest.importorskip("analysis.metadata")
    live = {
        "CLIPS_SCHEMA": highlights.CLIPS_SCHEMA,
        "WINDOWS_SCHEMA": highlights.WINDOWS_SCHEMA,
        "ORDER_SCHEMA": fusion.ORDER_SCHEMA,
        "INTENT_SCHEMA": intent.SCHEMA,
        "METADATA_SCHEMA": metadata.METADATA_SCHEMA,
        "BATCH_SCHEMA": metadata.BATCH_SCHEMA,
    }
    fixture = json.loads((FIXTURES / "pipelineSchemas.json").read_text(encoding="utf-8"))
    assert fixture == json.loads(json.dumps(live)), (
        "A pipeline schema changed: regenerate hosted/__tests__/pipelineSchemas.json"
    )


def test_tool_schema_fixture_is_the_live_one():
    mcp = pytest.importorskip("server.mcp")
    live = [{k: v for k, v in t.items() if k != "handler"} for t in mcp.TOOLS if t["name"] in OFFERED]
    fixture = json.loads((FIXTURES / "toolSchemas.json").read_text(encoding="utf-8"))
    assert {t["name"] for t in fixture} == OFFERED
    assert fixture == json.loads(json.dumps(live)), (
        "An offered tool changed: regenerate hosted/__tests__/toolSchemas.json"
    )
    try:
        from hosted.mcp_http import OFFERED_TOOLS
    except ImportError:
        return  # the engine half isn't joined into this tree yet
    assert set(OFFERED_TOOLS) == OFFERED


def _ts_string(source: str, name: str) -> str:
    """A TypeScript `export const NAME = '...' + '...'` as one string."""
    m = re.search(rf"export const {name}\s*=\s*\n?((?:.*\+\s*\n)*.*)", source)
    assert m, name
    parts = re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", m.group(1))
    return "".join(a or b for a, b in parts).replace("\\'", "'").replace('\\"', '"')


def test_the_web_box_keeps_the_desktop_box_rules():
    agent = pytest.importorskip("server.agent")
    box = (HOSTED / "geminiBox.ts").read_text(encoding="utf-8")
    # The web version's own words: they name only publish_plan (hosted/mcp_http.py).
    mcp_http = pytest.importorskip("hosted.mcp_http")
    assert _ts_string(box, "NEEDS_CLICK") == mcp_http.NEEDS_CLICK
    assert "schedule_clips_plan" not in mcp_http.NEEDS_CLICK
    assert _ts_string(box, "NO_ANSWER") == agent.NO_ANSWER
    assert _ts_string(box, "DEFERRED_PUBLISH") == agent.DEFERRED_PUBLISH
    assert f"export const MAX_TURNS = {agent.MAX_TURNS}\n" in box
    assert f"export const TOOL_OUTPUT_LIMIT = {agent.TOOL_OUTPUT_LIMIT}\n" in box
    human = re.search(r"HUMAN_ONLY = new Set\(\[(.*?)\]\)", box).group(1)
    assert set(re.findall(r"'([a-z_]+)'", human)) == agent.HUMAN_ONLY
    service = pytest.importorskip("server.woopsocial_service")
    assert f"export const DEFAULT_PER_DAY = {service.DEFAULT_PER_DAY}\n" in box


def test_the_shared_files_switch_only_in_the_hosted_build():
    api = (SRC / "lib" / "api.ts").read_text(encoding="utf-8")
    events = (SRC / "lib" / "useEvents.ts").read_text(encoding="utf-8")
    transport = (SRC / "lib" / "chatTransport.ts").read_text(encoding="utf-8")
    box = (SRC / "components" / "Assistant.tsx").read_text(encoding="utf-8")
    # The desktop engine stays where it was.
    assert "HOSTED ? engineUrl() : 'http://127.0.0.1:8765'" in api
    assert "const HOSTED = import.meta.env.VITE_HOSTED === '1'" in api
    assert "if (import.meta.env.VITE_HOSTED === '1') return" in events
    assert "export const hostedChat = import.meta.env.VITE_HOSTED === '1'" in transport
    # The desktop half of each call is the engine's /agent/* call, as before.
    for call in ("return api.agentStatus(spec)", "return api.agentModels()",
                 "return api.agentChat(message, history, defaults, model, where)"):
        assert call in transport, call
    # No static Firebase import anywhere the desktop build reaches.
    for source in (api, events, transport, box, (HOSTED / "hostedFetch.ts").read_text(encoding="utf-8")):
        assert not re.search(r"^import [^\n]*from 'firebase/", source, re.M)
    # Assistant.tsx: the transport, one hosted condition, the owner-off line.
    assert "import { chatApi as api, hostedChat, usePosting } from '../lib/chatTransport'" in box
    assert "const picker = hostedChat ? null : (" in box
    assert "{install && !hostedChat ? (" in box
    assert "disabled={busy || !posting.allowed}" in box


def test_the_fake_never_reaches_a_build():
    guard = "import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1'"
    found = 0
    for path in sorted(HOSTED.glob("*.ts")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "import('./fakeAi')" in line:
                found += 1
                # Behind the DEV check itself, which a build turns into false.
                assert any(guard in x for x in lines[max(0, i - 1): i + 1]), f"{path.name}:{i + 1}"
            if path.name != "fakeAi.ts":
                assert not re.match(r"import (?!type).*from '\./fakeAi'", line), f"{path.name}:{i + 1}"
    assert found >= 4


def test_no_em_dashes_in_the_new_page_text():
    for path in [*HOSTED.glob("*.ts"), SRC / "lib" / "chatTransport.ts"]:
        assert "—" not in path.read_text(encoding="utf-8"), path.name
