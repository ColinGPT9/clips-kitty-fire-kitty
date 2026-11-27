"""The settings Clips Kitty Fire Kitty's hosted engine runs with (deploy/hosted-settings.yaml).

Loaded the way the engine loads it (main.py load_config): every prompt goes to
the visitor's page (browser/gemini), no value anywhere names Ollama, and only
the listed settings differ from the shipped config/settings.yaml.
"""

import copy
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parent.parent
HOSTED = ROOT / "deploy" / "hosted-settings.yaml"
SHIPPED = ROOT / "config" / "settings.yaml"

# (path, hosted value). Everything else must equal the shipped file.
CHANGED = {
    ("model",): "browser/gemini",
    ("llm", "backend"): "browser/gemini",
    ("whisper", "model"): "small",
    ("whisper", "device"): "cpu",
    ("scoring", "creator_context_max"): 0,
    ("video", "encoder"): "cpu",
    ("video", "parallel_renders"): 2,
}


def _load(path):
    pytest.importorskip("numpy")  # main.py imports the pipeline
    from main import load_config

    return load_config(path)


def _values(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _values(v, (*path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _values(v, (*path, i))
    else:
        yield path, node


def _set(tree, path, value):
    for key in path[:-1]:
        tree = tree.setdefault(key, {})
    tree[path[-1]] = value


@pytest.fixture(autouse=True)
def _no_env_overrides(monkeypatch):
    # load_config reads a few environment overrides (Ollama host, data dir);
    # none may leak in from the machine running the tests.
    for name in ("CLIPS_STUDIO_OLLAMA_HOST", "CLIPS_STUDIO_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)


def test_backend_is_the_browser():
    config = _load(HOSTED)
    assert config["llm"]["backend"] == "browser/gemini"
    assert config["model"] == "browser/gemini"


def test_no_value_names_ollama():
    config = _load(HOSTED)
    bad = [(p, v) for p, v in _values(config) if isinstance(v, str) and v.strip().lower().startswith("ollama/")]
    assert bad == []


def test_wanted_values_already_in_the_shipped_file():
    config = _load(HOSTED)
    assert config.get("auto_upload") is False
    assert config["upload"]["enabled"] is False
    assert (config["llm"].get("translation_model") or "") == ""
    assert config["transcription"]["backend"] == "local"
    assert config["clips"]["outro"] is False


def test_only_the_listed_settings_differ():
    with open(HOSTED, encoding="utf-8") as f:
        hosted = yaml.safe_load(f)
    with open(SHIPPED, encoding="utf-8") as f:
        shipped = yaml.safe_load(f)
    expected = copy.deepcopy(shipped)
    for path, value in CHANGED.items():
        _set(expected, path, value)
    assert hosted == expected
