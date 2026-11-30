"""A hosted gaming run (CLIPS_KITTY_HOSTED=1, Clips Kitty Fire Kitty) renders
the layout the person placed with no AI model (DESIGN-R3 part C).

Local only: it needs cv2, FFmpeg and the gaming test clip, so it skips in CI.
Every model loader is replaced by one that records itself in
core.local_models.REFUSED and raises, so a test fails by itself if a model is
reached, whether or not the real guards are in this tree.
"""

import subprocess
from pathlib import Path

import pytest

GAMING = Path("D:/clips_research/editor-suite/blackbox/media/gaming/gaming_topleft_cam_1min.mp4")
CONFIG = {"clips": {}, "tracking": {"detector": "yolov8n-pose.pt", "sample_fps": 2.0}}
PLACED = {"preset": "split", "order": "cam_top", "divider": 0.45, "game_fit": "fill", "game_align": "center",
          "safe": "all", "cam": [0.0, 0.0, 0.3, 0.3], "panels": [], "by": "user"}


@pytest.fixture
def hosted_models(monkeypatch):
    """Hosted mode on, REFUSED cleared, and every model loader refusing."""
    pytest.importorskip("cv2")
    pytest.importorskip("numpy")
    from core import local_models

    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    monkeypatch.setattr(local_models, "REFUSED", [])

    def refusing(name):
        def fn(*_a, **_k):
            local_models.refuse_in_hosted(name)
        return fn

    from gaming import detect
    from video import tracker

    monkeypatch.setattr(tracker, "_get_model", refusing("YOLO"))
    monkeypatch.setattr(tracker, "compute_tracking", refusing("the standard tracker"))
    for name in ("_get_model", "head_in_box", "find_cam", "sample_tracks", "clip_cam", "speaking_scores"):
        monkeypatch.setattr(detect, name, refusing(f"detect.{name}"))
    try:
        from video import asd
    except ImportError:
        asd = None
    if asd is not None:
        monkeypatch.setattr(asd, "_load", refusing("TalkNet"))
    yield local_models
    local_models.REFUSED.clear()


@pytest.fixture
def clip(tmp_path):
    """Six seconds of the gaming test clip."""
    if not GAMING.is_file():
        pytest.skip("the gaming test clip is not on this PC")
    from core.binaries import ffmpeg

    out = tmp_path / "clip.mp4"
    try:
        r = subprocess.run([ffmpeg(), "-y", "-v", "error", "-ss", "10", "-t", "6", "-i", str(GAMING),
                            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)],
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("FFmpeg is not available")
    if r.returncode != 0 or not out.is_file():
        pytest.skip("FFmpeg could not cut the test clip")
    return out


def _size(path: Path) -> tuple:
    from core.modes import probe_size

    return probe_size(path)


# "shorts" is where the web page's picker starts (hosted/LayoutStep.tsx START).
@pytest.mark.parametrize("safe", ["all", "shorts"])
def test_the_placed_layout_renders_a_short_with_no_model(hosted_models, clip, tmp_path, safe):
    from gaming import run

    placed = {**PLACED, "safe": safe}
    g = run.prepare(clip, [], {**CONFIG, "clips": {"gaming_layout": placed}}, tmp_path / "work")
    assert g["by"] == "user" and g["cam"] == PLACED["cam"] and g["safe"] == safe
    out = tmp_path / "short.mp4"
    kept = run.render(clip, out, g, CONFIG)
    assert out.is_file() and _size(out) == (1080, 1920)
    assert kept["used_preset"] == "split" and kept["used_cam"] == PLACED["cam"]
    assert kept["safe"] == safe
    assert "face" not in kept
    assert hosted_models.REFUSED == []


def test_no_boxes_placed_means_no_webcam_and_no_search(hosted_models, clip, tmp_path):
    from gaming import run

    g = run.prepare(clip, [], {**CONFIG, "clips": {"gaming_layout": {"preset": "blurred"}}}, tmp_path / "w")
    assert g["cam"] is None and g["by"] == "user"
    g = run.prepare(clip, [], {**CONFIG, "clips": {}}, tmp_path / "w2")
    assert g["cam"] is None and g["by"] == "user"
    assert hosted_models.REFUSED == []


def test_a_layout_only_detection_could_decide_is_refused_and_recorded(hosted_models, clip, tmp_path):
    from gaming import run

    with pytest.raises(hosted_models.LocalModelRefused):
        run.render(clip, tmp_path / "x.mp4", {"cam": None, "by": "video"}, CONFIG)
    assert hosted_models.REFUSED == ["webcam detection (YOLO and TalkNet)"]


def test_a_failed_render_gives_the_blurred_clip_not_the_tracker(hosted_models, clip, tmp_path, monkeypatch):
    from core import pipeline
    from gaming import run

    def broken(*_a, **_k):
        raise RuntimeError("forced")

    monkeypatch.setattr(run, "_render_hosted", broken)
    out = tmp_path / "short.mp4"
    kept = pipeline._try_gaming_render(clip, out, {"gaming": PLACED}, CONFIG, None, "", True)
    assert kept is not None and kept["used_preset"] == "blurred" and kept["used_cam"] is None
    assert out.is_file() and _size(out) == (1080, 1920)
    assert hosted_models.REFUSED == []


def test_a_failed_prepare_gives_the_blurred_layout(hosted_models, tmp_path, monkeypatch):
    from core import pipeline
    from gaming import run

    def broken(*_a, **_k):
        raise RuntimeError("forced")

    monkeypatch.setattr(run, "prepare", broken)
    got = pipeline._gaming_prepare(tmp_path / "s.mp4", [], tmp_path, CONFIG)["gaming"]
    assert got["preset"] == "blurred" and got["cam"] is None and got["by"] == "user"
