"""The run bar's download label: Clips Kitty Fire Kitty takes uploads only, so it
never says "Downloading video". The desktop label is unchanged."""
import threading

import pytest

jobs = pytest.importorskip("server.jobs")


def _worker():
    w = jobs.Worker.__new__(jobs.Worker)
    w._progress = {1: {"fraction": 0.0, "stage": "", "label": ""}}
    w._progress_lock = threading.Lock()
    return w


def test_desktop_download_label_is_unchanged(monkeypatch):
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    w = _worker()
    w._record_progress(1, {"stage": "download"})
    assert w._progress[1]["label"] == "Downloading video"


def test_hosted_download_label_names_no_download(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    w = _worker()
    w._record_progress(1, {"stage": "download"})
    assert w._progress[1]["label"] == "Reading your video"
    w._record_progress(1, {"stage": "transcribe", "fraction": 0.5})
    assert w._progress[1]["label"] == "Transcribing speech"
