"""transcription/browser.py: Clips Kitty Fire Kitty's speech goes to Gemini in
the visitor's page, part by part, over the prompt bridge (bridge.ask faked).

Also the two loader guards this change adds: in hosted mode Whisper and
Silero are refused before their import, and on the desktop they are not."""

import base64
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from core import cancel, local_models
from core.binaries import ffmpeg
from core.local_models import LocalModelRefused
from llm.providers.base import LLMError
from transcription import browser, cloud, transcriber

VISITOR = "a" * 32
PAGE_GONE = (
    "Stopped: the Clips Kitty Fire Kitty page was closed, and Gemini runs in that page. "
    "Open the page again and press Retry."
)


def _ffmpeg_ok() -> bool:
    exe = ffmpeg()
    return bool(exe) and (Path(exe).exists() or shutil.which(exe) is not None)


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """150 s of sound: a tone 0-50 s and 127-150 s, silence between. So part 1
    (0-66 s) and part 3 (114-150 s) have sound and part 2 (54-126 s) is silent."""
    return _tone(tmp_path_factory, "if(lt(t\\,50)+gt(t\\,127)\\,0.5*sin(2*PI*440*t)\\,0)", 150)


@pytest.fixture(scope="module")
def loud_video(tmp_path_factory):
    """130 s of tone, so every part is sent: 0-66 s, 54-126 s and 114-130 s."""
    return _tone(tmp_path_factory, "0.5*sin(2*PI*440*t)", 130)


def _tone(tmp_path_factory, expr: str, seconds: int) -> Path:
    if not _ffmpeg_ok():
        pytest.skip("FFmpeg is not available")
    out = tmp_path_factory.mktemp("browser-stt") / f"fixture{seconds}.wav"
    result = subprocess.run(
        [ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc={expr}:s=16000:d={seconds}", str(out)],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not out.exists():
        pytest.skip(f"FFmpeg could not make the fixture: {result.stderr[:200]}")
    return out


@pytest.fixture(autouse=True)
def hosted(monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    local_models.REFUSED.clear()
    yield
    local_models.REFUSED.clear()


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """The retry's wait, recorded instead of slept."""
    slept: list[float] = []
    monkeypatch.setattr(browser, "_sleep", slept.append)
    return slept


@pytest.fixture
def page(monkeypatch):
    """A fake page: bridge.ask records each call and answers from a list (a
    dict is an answer, an exception is raised). The real hosted.bridge needs
    FastAPI; without it (the CI light venv) a stand-in module takes its place,
    with the same PAGE_GONE text."""
    import hosted
    from hosted import context

    try:
        from hosted import bridge
    except ImportError:
        bridge = types.ModuleType("hosted.bridge")
        bridge.PAGE_GONE = PAGE_GONE
        monkeypatch.setitem(sys.modules, "hosted.bridge", bridge)
        monkeypatch.setattr(hosted, "bridge", bridge, raising=False)
    assert bridge.PAGE_GONE == PAGE_GONE

    calls, answers = [], []

    def ask(visitor, **kw):
        calls.append({"visitor": visitor, **kw})
        nxt = answers.pop(0) if answers else {"language": "en", "segments": []}
        if isinstance(nxt, BaseException):
            raise nxt
        if isinstance(nxt, str):
            return {"text": nxt, "source": "in_cloud", "model": "gemini-test"}
        return {"text": json.dumps(nxt), "source": "in_cloud", "reason": "audio_cloud_only",
                "model": "gemini-test", "ms": 10}

    monkeypatch.setattr(bridge, "ask", ask, raising=False)
    with context.use(VISITOR):
        yield calls, answers


def _run(video, tmp_path, language=None):
    return browser.transcribe(video, "vid1", tmp_path / "transcripts", {"backend": "browser"}, language=language)


def test_parts_offsets_overlap_ownership_and_the_silent_part(video, page, tmp_path):
    calls, answers = page
    answers += [
        # part 1 audio starts at 0: 61 s belongs to part 2's window, dropped here
        {"language": "English", "segments": [{"start": 1.0, "end": 3.0, "text": "Hello there."},
                                             {"start": 61.0, "end": 61.8, "text": "late"}]},
        # part 3 audio starts at 114: 1.0 is 115 s (part 2's window), dropped; 14 is 128 s
        {"language": "en", "segments": [{"start": 1.0, "end": 1.5, "text": "dup"},
                                        {"start": 14.0, "end": 16.0, "text": "Back again!"}]},
    ]
    segments = _run(video, tmp_path)
    assert len(calls) == 2   # the silent middle part is never sent
    assert [round(c["audio"]["seconds"]) for c in calls] == [66, 36]
    for c in calls:
        assert c["kind"] == "audio" and c["purpose"] == "Transcribing speech"
        assert c["visitor"] == VISITOR
        assert c["schema"] == browser.SCHEMA and c["max_output_tokens"] == 8192
        assert c["audio"]["mime"] == "audio/mpeg"
        mp3 = base64.b64decode(c["audio"]["data"])
        assert mp3[:3] == b"ID3" or (mp3[0] == 0xFF and mp3[1] & 0xE0 == 0xE0)
        assert "The language is" not in c["prompt"]
        assert "in-game voices unless a person is clearly talking" in c["prompt"]
    assert "66-second part" in calls[0]["prompt"]
    assert [(s.start, s.end, s.text) for s in segments] == [(1.0, 3.0, "Hello there."), (128.0, 130.0, "Back again!")]
    data = json.loads((tmp_path / "transcripts" / "vid1.json").read_text(encoding="utf-8"))
    assert data["language"] == "en"   # "English" normalized
    assert data["source"] == "browser/gemini-test" and data["words_timed"] == "spread"
    assert data["video_id"] == "vid1" and len(data["segments"]) == 2


def test_clamp_sort_and_drop(video, page, tmp_path):
    calls, answers = page
    answers += [{"language": "en", "segments": [
        {"start": 20.0, "end": 22.0, "text": "third"},
        {"start": -3.0, "end": 2.0, "text": "first"},
        {"start": 1.5, "end": 4.0, "text": "second"},      # overlaps "first": pushed to 2.0
        {"start": 5.0, "end": 5.0, "text": "zero length"},
        {"start": 6.0, "end": 7.0, "text": "   "},
        {"start": "x", "end": 9.0, "text": "bad time"},
        "not a dict",
        {"start": 55.0, "end": 900.0, "text": "end clamped"},   # clamped to the part's 66 s
    ]}]
    segments = _run(video, tmp_path)
    got = [(s.start, s.end, s.text) for s in segments]
    assert got[:3] == [(0.0, 2.0, "first"), (2.0, 4.0, "second"), (20.0, 22.0, "third")]
    assert got[3][0] == 55.0 and got[3][1] == pytest.approx(66.0, abs=0.01)
    assert len(got) == 4


def test_a_phrase_across_a_part_boundary_keeps_its_whole_text(loud_video, page, tmp_path):
    """A sentence from 59 to 64 s (boundary 60 s) is whole in part 1's audio
    (0-66 s), so it is kept whole there. Part 2 (audio from 54 s) repeats it at
    59 s, before its own window: dropped. Part 2's next phrase starts at 63.5 s,
    inside the kept sentence: pushed forward to 64 s. Part 3's first phrase
    (120-121 s) lies inside part 2's last one (119-122 s): pushed past its own
    end, so dropped."""
    calls, answers = page
    sentence = "I can't believe he just ran me over."
    answers += [
        {"language": "en", "segments": [{"start": 59.0, "end": 64.0, "text": sentence}]},
        {"language": "en", "segments": [{"start": 5.0, "end": 10.0, "text": sentence},
                                        {"start": 9.5, "end": 13.0, "text": "That was crazy."},
                                        {"start": 65.0, "end": 68.0, "text": "Oh no."}]},
        {"language": "en", "segments": [{"start": 6.0, "end": 7.0, "text": "no"},
                                        {"start": 9.0, "end": 10.0, "text": "Yes."}]},
    ]
    segments = _run(loud_video, tmp_path)
    assert len(calls) == 3
    got = [(s.start, s.end, s.text) for s in segments]
    assert got == [(59.0, 64.0, sentence), (64.0, 67.0, "That was crazy."),
                   (119.0, 122.0, "Oh no."), (123.0, 124.0, "Yes.")]


def test_a_boundary_sentence_split_differently_by_the_next_part_is_not_repeated(loud_video, page, tmp_path):
    """Part 1 keeps a whole sentence from 58 to 63 s. Part 2 hears the same
    speech but splits it: its first half starts at 58.2 s (before its own
    window, dropped) and its second half runs 60.5-63.8 s. Pushing that half
    to 63 s would repeat "he just ran me over.", so it is dropped. The next
    phrase (after part 2's own overlap push, 63.8-66 s) is new speech and is
    kept. A phrase that only grazes the kept one is still pushed and kept (see
    the test above: 63.5 s pushed to 64 s)."""
    calls, answers = page
    sentence = "I can't believe he just ran me over."
    answers += [
        {"language": "en", "segments": [{"start": 58.0, "end": 63.0, "text": sentence}]},
        {"language": "en", "segments": [{"start": 4.2, "end": 6.5, "text": "I can't believe"},
                                        {"start": 6.5, "end": 9.8, "text": "he just ran me over."},
                                        {"start": 8.8, "end": 12.0, "text": "Wow, okay."}]},
    ]
    segments = _run(loud_video, tmp_path)
    got = [(s.start, s.end, s.text) for s in segments]
    assert got == [(58.0, 63.0, sentence), (63.8, 66.0, "Wow, okay.")]


def test_words_spread_by_length():
    words = browser.spread_words("a bbb.", 10.0, 15.0)
    assert words == [{"start": 10.0, "end": 11.0, "word": "a"}, {"start": 11.0, "end": 15.0, "word": "bbb."}]


def test_a_long_phrase_is_split_at_15_s():
    out = browser._shape(0.0, 40.0, " ".join(f"word{i}" for i in range(40)))
    assert len(out) >= 3 and all(s.end - s.start <= cloud.MAX_SEGMENT + 0.01 for s in out)
    assert out[0].start == 0.0 and out[-1].end == 40.0


def test_forced_language_is_in_the_prompt_and_wins(video, page, tmp_path):
    calls, answers = page
    answers += [{"language": "en", "segments": [{"start": 1, "end": 2, "text": "hola"}]}]
    _run(video, tmp_path, language="es")
    assert calls[0]["prompt"].endswith("The language is es.")
    data = json.loads((tmp_path / "transcripts" / "vid1.json").read_text(encoding="utf-8"))
    assert data["language"] == "es"


def test_one_retry_then_success(video, page, tmp_path):
    calls, answers = page
    answers += ["not json", {"language": "en", "segments": [{"start": 1, "end": 2, "text": "ok"}]},
                LLMError("provider_down", "Gemini couldn't answer"), {"language": "en", "segments": []}]
    segments = _run(video, tmp_path)
    assert len(calls) == 4 and [s.text for s in segments] == ["ok"]


@pytest.mark.parametrize("kind", ["provider_down", "rate_limited"])
def test_a_busy_answer_waits_before_the_second_try(video, page, tmp_path, waits, kind):
    calls, answers = page
    answers += [LLMError(kind, "Gemini is busy"), {"language": "en", "segments": []}]
    _run(video, tmp_path)
    assert waits == [browser.RETRY_WAIT_S] and browser.RETRY_WAIT_S == 5.0


def test_other_failures_retry_at_once(video, page, tmp_path, waits):
    calls, answers = page
    answers += ["not json", {"language": "en", "segments": []},
                LLMError("rejected", "no"), {"language": "en", "segments": []}]
    _run(video, tmp_path)
    assert waits == [] and len(calls) >= 4


def test_two_failures_fail_the_job_in_plain_words(video, page, tmp_path):
    calls, answers = page
    answers += [{"language": "en", "segments": []},
                LLMError("provider_down", "down"), {"segments": "not a list"}]
    with pytest.raises(RuntimeError) as e:
        _run(video, tmp_path)
    assert str(e.value) == "Gemini couldn't transcribe part 3 of the video. Press Retry."
    assert len(calls) == 3
    assert not (tmp_path / "transcripts" / "vid1.json").exists()


def test_page_gone_passes_through_without_a_retry(video, page, tmp_path):
    calls, answers = page
    answers += [LLMError("network", PAGE_GONE)]
    with pytest.raises(LLMError) as e:
        _run(video, tmp_path)
    assert e.value.message == PAGE_GONE and len(calls) == 1


def test_cancel_between_parts(video, page, tmp_path, monkeypatch):
    calls, answers = page
    seen = []

    def check_active():
        seen.append(1)
        if len(seen) == 2:
            raise cancel.CancelledError("vid1")

    monkeypatch.setattr(cancel, "check_active", check_active)
    with pytest.raises(cancel.CancelledError):
        _run(video, tmp_path)
    assert len(calls) == 1


def test_the_cache_is_written_and_reused(video, page, tmp_path):
    calls, answers = page
    answers += [{"language": "en", "segments": [{"start": 1, "end": 2, "text": "cached"}]}]
    online = {"backend": "browser"}
    first = transcriber.transcribe(video, "vid1", tmp_path / "t", online=online)
    n = len(calls)
    second = transcriber.transcribe(video, "vid1", tmp_path / "t", online=online)
    assert len(calls) == n == 2
    assert [s.text for s in first] == [s.text for s in second] == ["cached"]


def test_not_hosted_is_a_plain_error(video, tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPS_KITTY_HOSTED")
    with pytest.raises(RuntimeError) as e:
        _run(video, tmp_path)
    assert str(e.value) == "The browser transcription backend is only for Clips Kitty Fire Kitty."


# ---- the two loader guards --------------------------------------------------------


def test_whisper_and_silero_are_refused_in_hosted_mode(tmp_path):
    with pytest.raises(LocalModelRefused):
        transcriber._load_model("auto", "cpu")
    with pytest.raises(LocalModelRefused):
        cloud._speech_in(tmp_path / "part.mp3")
    assert local_models.REFUSED == ["Whisper", "Silero"]


def test_the_guards_do_nothing_on_the_desktop(tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPS_KITTY_HOSTED")

    class Reached(Exception):
        pass

    def whisper(*a, **k):
        raise Reached()

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = whisper
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(transcriber, "_cuda12_blas", lambda *a, **k: None)
    with pytest.raises(Reached):     # got past the guard to the real loader
        transcriber._load_model("small", "cpu")
    monkeypatch.delitem(sys.modules, "faster_whisper")
    monkeypatch.setitem(sys.modules, "faster_whisper.audio", None)   # import fails: "can't run"
    assert cloud._speech_in(tmp_path / "part.mp3") is None
    assert local_models.REFUSED == []


def test_preflight_browser_backend_is_fine_only_in_hosted_mode(tmp_path, monkeypatch):
    from core.preflight import check_cloud_transcription

    assert check_cloud_transcription("browser", tmp_path).ok
    monkeypatch.delenv("CLIPS_KITTY_HOSTED")
    assert not check_cloud_transcription("browser", tmp_path).ok
