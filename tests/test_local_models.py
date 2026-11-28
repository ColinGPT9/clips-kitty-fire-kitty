"""core/local_models.py: the web demo (CLIPS_KITTY_HOSTED=1) runs no local AI model;
the desktop app is unaffected."""
import pytest

from core import local_models


@pytest.fixture(autouse=True)
def _clear_refused():
    local_models.REFUSED.clear()
    yield
    local_models.REFUSED.clear()


def test_desktop_is_a_no_op(monkeypatch):
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    assert local_models.is_hosted() is False
    local_models.refuse_in_hosted("Whisper")  # must not raise on the desktop
    assert local_models.REFUSED == []


def test_hosted_refuses_and_records(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    assert local_models.is_hosted() is True
    with pytest.raises(local_models.LocalModelRefused) as info:
        local_models.refuse_in_hosted("YOLOv8")
    assert "YOLOv8" in str(info.value)
    assert "Firebase AI Logic" in str(info.value)
    assert local_models.REFUSED == ["YOLOv8"]


def test_refusal_is_a_runtime_error():
    # A RuntimeError, so a refusal never kills the job worker thread.
    assert issubclass(local_models.LocalModelRefused, RuntimeError)


def test_only_the_exact_value_1_means_hosted(monkeypatch):
    # Same rule as hosted/context.py and server/jobs.py.
    for value in ("true", "yes", "0", ""):
        monkeypatch.setenv("CLIPS_KITTY_HOSTED", value)
        assert local_models.is_hosted() is False
