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


class _Waits(list):
    """Every wait, recorded instead of slept, on a fake clock it moves on."""

    now = 0.0

    def sleep(self, seconds: float) -> None:
        self.append(round(seconds, 3))
        self.now += seconds


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    slept = _Waits()
    monkeypatch.setattr(browser, "_sleep", slept.sleep)
    monkeypatch.setattr(browser, "_clock", lambda: slept.now)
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
        if callable(nxt):
            nxt = nxt()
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


RATE_429 = ("Gemini couldn't answer, even in the cloud. Press Retry to try again. ([429 ] You exceeded "
            "your current quota, please check your plan and billing details.)")


@pytest.mark.parametrize("kind, message, wait", [
    ("provider_down", "Gemini is busy", 5.0),
    ("provider_down", "This model is currently experiencing high demand. [500 ]", 5.0),
    ("rate_limited", "Gemini is busy", 30.0),
    ("provider_down", RATE_429, 30.0),
    ("provider_down", "Quota exceeded for metric: generate_content_free_tier_requests", 30.0),
])
def test_a_busy_answer_waits_before_the_second_try(video, page, tmp_path, waits, kind, message, wait):
    calls, answers = page
    answers += [LLMError(kind, message), {"language": "en", "segments": []}]
    _run(video, tmp_path)
    # the retry's wait, then part 3 paced from the retry's start
    assert waits == [wait, browser.PART_GAP_S] and len(calls) == 3
    assert browser.RETRY_WAIT_S == 5.0 and browser.RATE_WAIT_S == 30.0


def test_parts_start_at_least_4_5_s_apart(loud_video, page, tmp_path, waits):
    calls, answers = page
    assert browser.PART_GAP_S == 4.5
    _run(loud_video, tmp_path)
    assert len(calls) == 3 and waits == [4.5, 4.5]


def test_a_slow_answer_counts_towards_the_gap(loud_video, page, tmp_path, waits):
    calls, answers = page

    def slow():
        waits.now += 3.0   # Gemini took 3 s
        return {"language": "en", "segments": []}

    answers += [slow, slow, slow]
    _run(loud_video, tmp_path)
    assert waits == [1.5, 1.5]


def test_a_run_stays_under_15_requests_a_minute(page, waits, tmp_path, monkeypatch):
    """Nine parts sent at once by an instant page: any 60 s holds at most 14."""
    calls, answers = page
    starts = []
    pace = browser._Pacer()
    for _ in range(20):
        pace.wait()
        starts.append(waits.now)
    assert max(sum(1 for t in starts if a <= t < a + 60) for a in starts) <= 14


# Made-up answers shaped like a real case, for part 6 (300-360 s, sent as
# 294-366 s), times relative to the part: the first came back with a 200 and
# almost no words, the second is a normal answer.
EMPTY_PART_6 = {"language": "en", "segments": [
    {"start": 8.0, "end": 9.9, "text": "Okay, let us see what this does."},
    {"start": 10.4, "end": 27.7, "text": "Hmm"},
    {"start": 27.7, "end": 71.0, "text": "wow."}]}
NORMAL_PART_6 = {"language": "en", "segments": [
    {"start": 12.2, "end": 12.8, "text": "I see it."},
    {"start": 17.6, "end": 19.0, "text": "Green box moves left now."},
    {"start": 24.6, "end": 26.3, "text": "Look at the corner over there."},
    {"start": 35.8, "end": 36.5, "text": "Stay here."},
    {"start": 36.7, "end": 37.6, "text": "Hold on."},
    {"start": 38.0, "end": 39.9, "text": "Turn around and look up."},
    {"start": 54.7, "end": 55.5, "text": "How far is it?"},
    {"start": 59.2, "end": 60.4, "text": "We are almost there."}]}
EMPTY = {"language": "en", "segments": []}


def test_a_nearly_empty_part_6_is_asked_again_within_the_pacing(loud_video, page, tmp_path, waits, capsys):
    calls, answers = page
    answers += [EMPTY, EMPTY_PART_6, NORMAL_PART_6, EMPTY]
    segments = _run(loud_video, tmp_path)
    assert len(calls) == 4
    assert calls[2]["audio"] == calls[1]["audio"] and calls[2]["prompt"] == calls[1]["prompt"]
    texts = [s.text for s in segments]
    assert "We are almost there." in texts and "Hmm" not in texts and "wow." not in texts
    assert waits == [browser.PART_GAP_S] * 3   # the second ask is paced like a part
    out = capsys.readouterr().out
    assert "Part 2: Gemini's answer looks nearly empty (a phrase of 17 s with 1 word), asking once more" in out
    assert "Part 2: the second answer is fine" in out


def test_a_normal_part_is_not_asked_again(loud_video, page, tmp_path, waits):
    calls, answers = page
    answers += [EMPTY, NORMAL_PART_6, EMPTY]
    _run(loud_video, tmp_path)
    assert len(calls) == 3 and waits == [browser.PART_GAP_S] * 2


def test_the_rule_flags_only_nearly_empty_answers():
    def check(answer, length=72.0):
        return browser._nearly_empty(browser._phrases(answer["segments"], length))

    assert check(EMPTY_PART_6) and not check(NORMAL_PART_6) and not check(EMPTY)
    # spread thin over many short phrases, with no long one
    thin = {"segments": [{"start": t, "end": t + 5, "text": "uh"} for t in range(0, 60, 6)]}
    assert check(thin) == "10 words over 50 s of phrases"
    # a long phrase that really has its words is fine
    assert not check({"segments": [{"start": 0, "end": 12, "text": " ".join(["word"] * 30)}]})


def test_a_quiet_part_is_asked_at_most_twice_and_the_better_answer_kept(loud_video, page, tmp_path, waits, capsys):
    """Gameplay only: Gemini says nobody talks (no second ask, see the test
    above), or answers with a long wordless phrase both times (asked twice,
    never more)."""
    calls, answers = page
    hum = {"language": "en", "segments": [{"start": 8, "end": 68, "text": "Hmm."}]}
    hum2 = {"language": "en", "segments": [{"start": 8, "end": 22, "text": "Hmm, yeah."}]}
    answers += [EMPTY, hum, hum2, EMPTY]
    segments = _run(loud_video, tmp_path)
    assert len(calls) == 4 and waits == [browser.PART_GAP_S] * 3
    assert [s.text for s in segments] == ["Hmm, yeah."]
    assert "the second answer is nearly empty too (a phrase of 14 s with 2 words), keeping it" in capsys.readouterr().out

    calls.clear()
    answers += [EMPTY, hum2, hum, EMPTY]
    segments = _run(loud_video, tmp_path / "again")
    assert len(calls) == 4 and [s.text for s in segments] == ["Hmm, yeah."]
    assert "keeping the first" in capsys.readouterr().out


def test_a_failed_second_ask_keeps_the_first_answer(loud_video, page, tmp_path, waits, capsys):
    calls, answers = page
    answers += [EMPTY, EMPTY_PART_6, LLMError("provider_down", "down"), LLMError("provider_down", "down"), EMPTY]
    segments = _run(loud_video, tmp_path)
    assert len(calls) == 5 and any("Hmm" in s.text for s in segments)
    assert "the second ask failed, keeping the first answer" in capsys.readouterr().out


def test_an_empty_second_answer_does_not_replace_a_few_real_words(loud_video, page, tmp_path, waits, capsys):
    calls, answers = page
    answers += [EMPTY, EMPTY_PART_6, EMPTY, EMPTY]
    segments = _run(loud_video, tmp_path)
    assert len(calls) == 4 and "Okay, let us see what this does." in [s.text for s in segments]
    assert "the second answer is nearly empty too (no words), keeping the first" in capsys.readouterr().out


def test_other_failures_retry_at_once(video, page, tmp_path, waits):
    calls, answers = page
    answers += ["not json", {"language": "en", "segments": []},
                LLMError("rejected", "no"), {"language": "en", "segments": []}]
    _run(video, tmp_path)
    # no retry wait: only the pacing between requests
    assert waits == [browser.PART_GAP_S] * 3 and len(calls) == 4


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


def test_part_1_is_read_without_a_seek_and_later_parts_keep_the_cloud_command(monkeypatch, tmp_path):
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    browser._extract(tmp_path / "v.mp4", tmp_path / "a.mp3", 0.0, 66.0)
    browser._extract(tmp_path / "v.mp4", tmp_path / "b.mp3", 54.0, 72.0)
    assert "-ss" not in seen[0] and seen[0][seen[0].index("-t") + 1] == "66.00"
    assert seen[1][seen[1].index("-ss") + 1] == "54.00"
    assert seen[0][seen[0].index("-i"):-1] == seen[1][seen[1].index("-i"):-1]


def test_part_1_keeps_the_sound_before_a_late_video_start(tmp_path):
    """A file whose video starts 3.5 s after its sound (as the GTA 6 sample
    does): "-ss 0" would drop 3.4 s of part 1's sound; the browser path keeps
    all of it, so phrase times in part 1 are not early."""
    if not _ffmpeg_ok():
        pytest.skip("FFmpeg is not available")
    src = tmp_path / "late.mp4"
    made = subprocess.run(
        [ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "aevalsrc=0.5*sin(2*PI*440*t):s=16000:d=20",
         "-itsoffset", "3.5", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=16.5",
         "-map", "0:a", "-map", "1:v", "-c:v", "libx264", "-c:a", "aac", str(src)],
        capture_output=True, text=True,
    )
    if made.returncode != 0:
        pytest.skip(f"FFmpeg could not make the fixture: {made.stderr[:200]}")
    out = browser._extract(src, tmp_path / "p1.mp3", 0.0, 12.0)
    assert abs(cloud._duration(out) - 12.0) < 0.2
