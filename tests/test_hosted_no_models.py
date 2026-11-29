"""Clips Kitty Fire Kitty (CLIPS_KITTY_HOSTED=1) loads no local AI model.

Every loader below calls core.local_models.refuse_in_hosted() before its heavy
import, and the "can it run" doors (available()) answer False in hosted mode so
the pipeline takes its "go on without it" path. The Whisper and Silero loaders
in transcription/ have their own tests.

The model packages are blocked in sys.modules (an import of them raises
ImportError), so a LocalModelRefused here proves the guard ran before the
import. With the variable unset, the same loaders get past the guard and reach
that blocked import: the desktop behaviour is unchanged.

Runs in the CI light venv: numpy and cv2 are stubbed when they are missing.
"""

import importlib
import sys
import types
from unittest import mock

import pytest

from core import local_models
from core.local_models import REFUSED, LocalModelRefused

MODEL_PACKAGES = ("ultralytics", "torch", "rapidocr_onnxruntime", "onnxruntime", "piper",
                  "piper.download_voices")


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = mock.MagicMock(name=f"{self.__name__}.{name}")
        setattr(self, name, value)
        return value


def _missing(name: str) -> bool:
    try:
        importlib.import_module(name)
    except ImportError:
        return True
    return False


@pytest.fixture
def load(monkeypatch):
    """Import a module, with numpy and cv2 stubbed when this venv lacks them.
    Modules imported against a stub are dropped again afterwards, so no other
    test sees them."""
    added: list[str] = []

    def _load(name: str):
        stubs = [m for m in ("numpy", "cv2") if _missing(m)]
        if not stubs:
            return importlib.import_module(name)
        before = set(sys.modules)
        sys.modules.pop(name, None)
        for m in stubs:
            monkeypatch.setitem(sys.modules, m, _Stub(m))
        module = importlib.import_module(name)
        added.extend(set(sys.modules) - before - set(stubs))
        return module

    yield _load
    for name in added:
        sys.modules.pop(name, None)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    REFUSED.clear()
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    for name in MODEL_PACKAGES:
        monkeypatch.setitem(sys.modules, name, None)  # importing it raises ImportError
    yield
    REFUSED.clear()


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    assert local_models.is_hosted()


# (module, how to call its loader, the name it refuses with)
def _tracker_model(m, tmp):
    m._get_model("yolov8n-pose.pt")


def _tracker_cascades(m, tmp):
    m._get_cascades()


def _thumbnail_faces(m, tmp):
    m._faces(None)


def _asd_load(m, tmp):
    m._load()


def _panns_load(m, tmp):
    m.load()


def _game_text_ocr(m, tmp):
    m._ocr(None)


def _voice_turns_load(m, tmp):
    m.load()


def _dub_download(m, tmp):
    import multilingual.voices as voices

    with mock.patch.object(voices, "resolve", return_value=("en_US-test-medium", None)):
        m.ensure_voice("en", tmp / "voices")


def _dub_load_voice(m, tmp):
    m._load_voice(tmp / "en_US-test-medium.onnx")


def _ball_model(m, tmp):
    m._model("yolov8n.pt")


def _scorebug_rec(m, tmp):
    m.rec_line(None)


def _plugin_download(m, tmp):
    m.download(tmp, {"source": "ollama", "name": "x", "id": "x"})


LOADERS = [
    ("video.tracker", _tracker_model, "YOLOv8"),
    ("video.tracker", _tracker_cascades, "Haar face cascade"),
    ("video.thumbnail", _thumbnail_faces, "Haar face cascade"),
    ("video.asd", _asd_load, "TalkNet"),
    ("analysis.panns", _panns_load, "PANNs"),
    ("analysis.game_text", _game_text_ocr, "RapidOCR"),
    ("analysis.voice_turns", _voice_turns_load, "voice models"),
    ("multilingual.dub", _dub_download, "Piper voice"),
    ("multilingual.dub", _dub_load_voice, "Piper voice"),
    ("sports.soccer.ball", _ball_model, "YOLOv8"),
    ("sports.core.scorebug", _scorebug_rec, "RapidOCR"),
    ("plugins.models", _plugin_download, "plugin model download"),
]
IDS = [f"{mod}:{call.__name__.lstrip('_')}" for mod, call, _ in LOADERS]


@pytest.mark.parametrize("module, call, what", LOADERS, ids=IDS)
def test_every_loader_refuses_in_hosted_mode(module, call, what, load, hosted, tmp_path, capsys):
    m = load(module)
    with pytest.raises(LocalModelRefused):
        call(m, tmp_path)
    assert REFUSED == [what]
    assert "the web demo runs none" in capsys.readouterr().out


def test_a_refusal_is_a_runtime_error():
    # The job worker's handlers catch Exception: a refusal never kills the thread.
    assert issubclass(LocalModelRefused, RuntimeError)


def test_refused_loaders_cache_nothing(load, hosted, tmp_path):
    tracker = load("video.tracker")
    with pytest.raises(LocalModelRefused):
        tracker._get_model("yolov8n-pose.pt")
    assert tracker._model is None
    ball = load("sports.soccer.ball")
    with pytest.raises(LocalModelRefused):
        ball._model("yolov8n.pt")
    assert "yolov8n.pt" not in ball._models


# With the variable unset the guard does nothing: the loader goes on to its own
# (blocked) import, exactly as before. The Haar cascade loaders are left out
# here: on the desktop they read real files through cv2, which their own tests
# cover.
CACHES = {
    "analysis.game_text": [("_engine", None)],
    "analysis.voice_turns": [("_sessions", dict)],
    "video.tracker": [("_model", None)],
    "video.asd": [("_model", None)],
}
DESKTOP = [row for row in LOADERS if row[2] != "Haar face cascade"]


@pytest.mark.parametrize("module, call, what", DESKTOP, ids=[f"{m}:{c.__name__.lstrip('_')}"
                                                             for m, c, _ in DESKTOP])
def test_desktop_loaders_get_past_the_guard(module, call, what, load, tmp_path, monkeypatch):
    m = load(module)
    # A loader keeps what it loaded at module level; an earlier test in the
    # same run may have filled it, and the loader would then skip its import.
    for name, empty in CACHES.get(module, ()):
        monkeypatch.setattr(m, name, empty() if callable(empty) else empty)
    expected = (ImportError,)
    if module == "plugins.models":
        expected = (m.ModelError,)  # its first check after the guard: Ollama models aren't fetched
    if module == "multilingual.dub" and call is _dub_download:
        expected = ()  # the download error is caught and reported as None
    if expected:
        with pytest.raises(expected):
            call(m, tmp_path)
    else:
        assert call(m, tmp_path) is None
    assert REFUSED == []


# ---- the "can it run" doors -----------------------------------------------------------


def _ready_asd(m, monkeypatch, tmp):
    weights = tmp / "pretrain_TalkSet.model"
    weights.write_bytes(b"x")
    monkeypatch.setattr(m, "weights_path", lambda: weights)
    monkeypatch.setattr(m, "_VENDOR", tmp)


def _ready_panns(m, monkeypatch, tmp):
    weights = tmp / "panns.pth"
    weights.write_bytes(b"x")
    monkeypatch.setattr(m, "weights_path", lambda: weights)
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))


def _ready_game_text(m, monkeypatch, tmp):
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", types.ModuleType("rapidocr_onnxruntime"))


def _ready_voice_turns(m, monkeypatch, tmp):
    weights = tmp / "voice.onnx"
    weights.write_bytes(b"x")
    monkeypatch.setattr(m, "weights_path", lambda name=None: weights)
    monkeypatch.setitem(sys.modules, "onnxruntime", types.ModuleType("onnxruntime"))
    if _missing("numpy"):
        monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))


DOORS = [
    ("video.asd", _ready_asd),
    ("analysis.panns", _ready_panns),
    ("analysis.game_text", _ready_game_text),
    ("analysis.voice_turns", _ready_voice_turns),
]


@pytest.mark.parametrize("module, ready", DOORS, ids=[m for m, _ in DOORS])
def test_available_is_true_on_the_desktop_and_false_hosted(module, ready, load, monkeypatch, tmp_path):
    m = load(module)
    ready(m, monkeypatch, tmp_path)
    assert m.available() is True  # desktop: unchanged
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    assert m.available() is False
    assert REFUSED == []  # a closed door is not a refusal: nothing tried to load


@pytest.mark.parametrize("module", [m for m, _ in DOORS])
def test_available_is_false_hosted_even_with_nothing_blocked(module, load, hosted):
    assert load(module).available() is False


def test_the_path_helpers_are_not_guarded(hosted):
    # They only resolve a path (review-r3 minor 1); the plugin status page calls them.
    from core import binaries

    assert binaries.yolo_weights("yolov8n.pt")
    assert binaries.whisper_model("small")
    assert REFUSED == []
