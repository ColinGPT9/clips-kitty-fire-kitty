"""Transcription by Gemini in the visitor's page: Clips Kitty Fire Kitty only.

The web demo runs no AI model on the server, so there is no Whisper there.
Instead the video's sound is cut into parts of CHUNK_S seconds (with OVERLAP
seconds of shared audio each side), and each part is handed to the visitor's
open page over the prompt bridge (hosted/bridge.py, kind "audio"). The page
sends it to cloud Gemini through Firebase AI Logic, which sends only text and
pictures to Gemini Nano, so speech always goes to the cloud.

Gemini answers with phrases and their times. The words inside a phrase are
not timed by Gemini: each phrase's time is spread over its words by length
(the rule captions already use for edited text), so the transcript says
"words_timed": "spread". The result is written to the same cache file, in the
same shape, as a local transcript.

A part FFmpeg's silencedetect finds silent from start to end is not sent.
That is no model: it is the same FFmpeg filter analysis/tighten.py uses.
"""

import base64
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from core import cancel, progress
from core.binaries import ffmpeg
from core.models import Segment
from llm.providers.base import LLMError
from transcription import cloud

NOT_HOSTED = "The browser transcription backend is only for Clips Kitty Fire Kitty."
PURPOSE = "Transcribing speech"
CHUNK_S = 60.0          # seconds of video per part (can drop to 30 if the times prove poor)
OVERLAP = 6.0           # seconds of audio shared with each neighbouring part (the prompt's longest phrase)
SILENCE_DB = "-50dB"    # a part quieter than this from start to end is silent
# Thinking tokens count against this on a thinking model, so leave room for
# them on top of a minute of phrases.
MAX_OUTPUT_TOKENS = 8192
RETRY_WAIT_S = 5.0      # before the second try after a busy answer
# The Gemini Developer API's free tier allows 15 requests a minute for the
# whole Firebase project. Parts start at least PART_GAP_S apart (start to
# start), so one run stays under it with room for a few text prompts.
PART_GAP_S = 4.5
# Google's 429 asks for about 20 to 30 s. The page's own cloud retry waits
# only 2 s, so a part still refused for the rate waits this long, once,
# before the engine's single retry.
RATE_WAIT_S = 30.0
# Gemini can answer a part that has speech with a 200 and almost no words: in
# one real run, a part came back as one word over 17 s and one over 43 s. Such
# a part is asked once more (paced like any part). Picked from every part of
# three real runs: real phrases ran at most 7.3 s and 1.4 s a word, and every
# real part had at least 2.8 words a second of phrase time; the empty part
# had a 43 s one-word phrase and 0.14 words a second.
LONG_PHRASE_S = 10.0     # a phrase at least this long...
SLOW_PHRASE_S = 2.5      # ...with more than this many seconds a word has lost its words
PART_PHRASE_S = 10.0     # a part whose phrases cover at least this long...
PART_WORDS_PER_S = 0.75  # ...with fewer words a second than this is nearly empty
_BUSY = ("provider_down", "rate_limited")
_RATE = re.compile(r"429|quota|rate.?limit|resource.?exhausted|too many requests", re.IGNORECASE)
_sleep = time.sleep     # replaced in tests
_clock = time.monotonic  # replaced in tests

PROMPT = (
    "Transcribe exactly what the people in this audio say, in the language they speak.\n"
    "It is a {seconds:.0f}-second part of a gaming video: ignore game sounds, music and\n"
    "in-game voices unless a person is clearly talking. Do not translate, summarise or\n"
    "invent. If nobody speaks, return no segments.\n"
    "Split the speech into short phrases of 2 to 6 seconds, at natural pauses, and end\n"
    "each sentence with . ! or ?. For each phrase give start and end in seconds from the\n"
    "start of this audio (decimals, e.g. 12.4). Keep filler words like \"um\" and \"uh\".\n"
    "Also give the main language as a two-letter code."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "text": {"type": "string"},
                },
                "required": ["start", "end", "text"],
            },
        },
    },
    "required": ["language", "segments"],
}


class _BadAnswer(Exception):
    """Gemini's answer is not the JSON the schema asks for."""


def failed(part: int) -> str:
    return f"Gemini couldn't transcribe part {part} of the video. Press Retry."


def prompt_for(seconds: float, language: str | None) -> str:
    text = PROMPT.format(seconds=seconds)
    if language:
        text += f"\nThe language is {language}."
    return text


def transcribe(video_path: Path, video_id: str, transcript_dir: Path, online: dict,
               language: str | None = None) -> list[Segment]:
    from core.local_models import is_hosted

    if not is_hosted():
        raise RuntimeError(NOT_HOSTED)
    from hosted import bridge, context
    from llm.browser_bridge import NO_PAGE, _job_of_this_thread

    visitor = context.current()
    if not visitor:
        raise LLMError("not_configured", NO_PAGE)
    job_id, active_video = _job_of_this_thread(visitor)

    duration = cloud._duration(video_path)
    n = max(1, int(-(-duration // CHUNK_S)))
    starts = [i * CHUNK_S for i in range(n)]
    print(f"  Transcribing with Gemini in your browser, {n} part(s)...")

    pace = _Pacer()
    segments: list[Segment] = []
    detected = ""
    model = ""
    silent = 0
    with tempfile.TemporaryDirectory(prefix="ck-browser-stt-") as tmp:
        for i, start in enumerate(starts):
            cancel.check_active()
            clip_from = max(0.0, start - OVERLAP)
            seconds = max(0.1, min(duration, start + CHUNK_S + OVERLAP) - clip_from)
            audio = _extract(video_path, Path(tmp) / f"part{i}.mp3", clip_from, seconds)
            if _silent(audio, seconds):
                silent += 1
                print(f"      Part {i + 1} of {n} ({seconds:.0f} s): silent, not sent")
            else:
                print(f"      Part {i + 1} of {n} ({seconds:.0f} s) to Gemini")
                payload = {"mime": "audio/mpeg", "data": base64.b64encode(audio.read_bytes()).decode("ascii"),
                           "seconds": round(seconds, 2)}
                answer, parsed, phrases = _ask_full_part(bridge, visitor, job_id, active_video or video_id,
                                                         i + 1, prompt_for(seconds, language), payload,
                                                         seconds, pace)
                model = model or str(answer.get("model") or "")
                detected = detected or cloud.normalize_language(str(parsed.get("language") or ""))
                own_end = start + CHUNK_S if i < n - 1 else float("inf")
                for seg in phrases:
                    s, e = seg["start"] + clip_from, seg["end"] + clip_from
                    if not start <= s < own_end:   # the overlap is context; a phrase belongs where it starts
                        continue
                    if segments and s < segments[-1].end:   # overlaps the last part's final phrase
                        if segments[-1].end - s > (e - s) / 2:
                            continue   # mostly the same speech again: keep the first copy, never repeat words
                        s = segments[-1].end
                    if e > s:
                        segments.extend(_shape(s, e, seg["text"]))
            progress.emit(stage="transcribe", fraction=(i + 1) / n)
    if silent:
        print(f"      Nobody speaks in {silent} part(s), not sent")

    lang = (language or detected or "en").lower()
    transcript_dir.mkdir(parents=True, exist_ok=True)
    out = {"video_id": video_id, "language": lang, "source": f"browser/{model or 'gemini'}",
           "words_timed": "spread", "segments": [vars(s) for s in segments]}
    (transcript_dir / f"{video_id}.json").write_text(json.dumps(out), encoding="utf-8")
    print(f"      {len(segments)} segments ({lang})")
    return segments


class _Pacer:
    """Keeps the requests of one run at least PART_GAP_S apart, start to start."""

    def __init__(self):
        self.last: float | None = None

    def wait(self) -> None:
        if self.last is not None:
            gap = self.last + PART_GAP_S - _clock()
            if gap > 0:
                _sleep(gap)
        self.last = _clock()


def _extract(video_path: Path, out: Path, start: float, seconds: float) -> Path:
    """cloud._extract, but with no seek for the first part. In a file whose
    video starts after its sound (the sample's video starts at 3.5 s), FFmpeg's
    "-ss 0" before the input drops the sound before the video's start, so part
    1's audio began 3.41 s late and every phrase time in it came back that much
    early. Reading from the start without a seek keeps all of it. Later parts
    seek exactly, so they keep cloud._extract's command."""
    if start > 0:
        return cloud._extract(video_path, out, start, seconds)
    result = subprocess.run(
        [ffmpeg(), "-v", "error", "-y", "-t", f"{seconds:.2f}",
         "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k", str(out)],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not out.exists():
        raise RuntimeError(f"Could not extract audio for transcription: {result.stderr.strip()[:200]}")
    return out


def _rate_limited(e: LLMError) -> bool:
    """Gemini refused for the rate (a 429): the page passes Google's words on."""
    return getattr(e, "kind", "") == "rate_limited" or bool(_RATE.search(str(getattr(e, "message", e))))


def _ask_part(bridge, visitor, job_id, video_id, part: int, prompt: str, audio: dict,
              pace: _Pacer | None = None) -> tuple[dict, dict]:
    """One part, retried once on a failed or misshapen answer. A page that has
    gone (PAGE_GONE) and a cancel pass straight through. When the first answer
    failed because Gemini was busy, the second try waits RETRY_WAIT_S first, so
    several visitors at once do not hit it again at once; when it was refused
    for the rate, it waits RATE_WAIT_S, the time Google asks for."""
    pace = pace or _Pacer()
    why = ""
    for attempt in (1, 2):
        if attempt == 2 and why == "rate limited":
            _sleep(RATE_WAIT_S)
        elif attempt == 2 and why in _BUSY:
            _sleep(RETRY_WAIT_S)
        pace.wait()
        try:
            answer = bridge.ask(visitor, job_id=job_id, video_id=video_id, purpose=PURPOSE, kind="audio",
                                prompt=prompt, schema=SCHEMA, max_output_tokens=MAX_OUTPUT_TOKENS,
                                audio=audio)
            return answer, _parse(answer.get("text"))
        except LLMError as e:
            if getattr(e, "message", str(e)) == bridge.PAGE_GONE:
                raise
            why = "rate limited" if _rate_limited(e) else (e.kind if hasattr(e, "kind") else "error")
        except _BadAnswer:
            why = "not the JSON asked for"
        print(f"      Part {part}: Gemini's answer failed ({why}), attempt {attempt} of 2")
    raise RuntimeError(failed(part))


def _ask_full_part(bridge, visitor, job_id, video_id, part: int, prompt: str, audio: dict,
                   seconds: float, pace: _Pacer) -> tuple[dict, dict, list[dict]]:
    """_ask_part, and once more when the answer is nearly empty (see
    _nearly_empty). The second ask goes through the same pacing. If it is
    nearly empty too, has no words, or fails, the answer with more words is
    kept (the first on a tie)."""
    answer, parsed = _ask_part(bridge, visitor, job_id, video_id, part, prompt, audio, pace)
    phrases = _phrases(parsed.get("segments"), seconds)
    why = _nearly_empty(phrases)
    if not why:
        return answer, parsed, phrases
    print(f"      Part {part}: Gemini's answer looks nearly empty ({why}), asking once more")
    try:
        answer2, parsed2 = _ask_part(bridge, visitor, job_id, video_id, part, prompt, audio, pace)
    except RuntimeError:
        print(f"      Part {part}: the second ask failed, keeping the first answer")
        return answer, parsed, phrases
    phrases2 = _phrases(parsed2.get("segments"), seconds)
    why2 = _nearly_empty(phrases2)
    if not why2 and phrases2:   # no phrases is not better than a few words
        print(f"      Part {part}: the second answer is fine")
        return answer2, parsed2, phrases2
    why2 = why2 or "no words"
    if _words(phrases2) > _words(phrases):
        print(f"      Part {part}: the second answer is nearly empty too ({why2}), keeping it: "
              f"it has more words ({_words(phrases2)} against {_words(phrases)})")
        return answer2, parsed2, phrases2
    print(f"      Part {part}: the second answer is nearly empty too ({why2}), keeping the first: "
          f"it has as many words or more ({_words(phrases)} against {_words(phrases2)})")
    return answer, parsed, phrases


def _words(phrases: list[dict]) -> int:
    return sum(len(p["text"].split()) for p in phrases)


def _nearly_empty(phrases: list[dict]) -> str:
    """Why a part's phrases look like Gemini lost the words, or "" when they
    look fine. No phrases at all is fine: Gemini says nobody talks (gameplay
    only), so a quiet part is never asked again for that."""
    for p in phrases:
        length, words = p["end"] - p["start"], len(p["text"].split())
        if length >= LONG_PHRASE_S and length > SLOW_PHRASE_S * words:
            return f"a phrase of {length:.0f} s with {words} word{'' if words == 1 else 's'}"
    covered = sum(p["end"] - p["start"] for p in phrases)
    words = _words(phrases)
    if covered >= PART_PHRASE_S and words < PART_WORDS_PER_S * covered:
        return f"{words} words over {covered:.0f} s of phrases"
    return ""


def _parse(text) -> dict:
    try:
        data = json.loads(text or "")
    except (TypeError, ValueError):
        raise _BadAnswer() from None
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        raise _BadAnswer()
    return data


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _phrases(raw: list, length: float) -> list[dict]:
    """Gemini's phrases for one part: empty or backwards ones dropped, times
    clamped to the part, sorted, and a start that overlaps the previous end
    pushed forward to it. Times are still relative to the part."""
    kept = []
    for seg in raw or []:
        if not isinstance(seg, dict):
            continue
        start, end, text = _num(seg.get("start")), _num(seg.get("end")), str(seg.get("text") or "").strip()
        if start is None or end is None or not text:
            continue
        start, end = min(max(0.0, start), length), min(max(0.0, end), length)
        if end > start:
            kept.append({"start": start, "end": end, "text": text})
    kept.sort(key=lambda s: s["start"])
    out: list[dict] = []
    for seg in kept:
        if out and seg["start"] < out[-1]["end"]:
            seg["start"] = out[-1]["end"]
        if seg["end"] > seg["start"]:
            out.append(seg)
    return out


def spread_words(text: str, start: float, end: float) -> list[dict]:
    """The phrase's time spread over its words by character length (as
    video/captions.py does for edited text), rounded to 0.01. Each token
    keeps its punctuation."""
    tokens = text.split()
    weights = [max(1, len(t)) for t in tokens]
    total = sum(weights) or 1
    span = end - start
    words, t = [], start
    for token, weight in zip(tokens, weights):
        step = span * weight / total
        words.append({"start": round(t, 2), "end": round(t + step, 2), "word": token})
        t += step
    if words:
        words[-1]["end"] = round(end, 2)
    return words


def _shape(start: float, end: float, text: str) -> list[Segment]:
    words = spread_words(text, start, end)
    if not words:
        return []
    if end - start > cloud.MAX_SEGMENT:
        return cloud.group_words(words)
    return [Segment(start=round(start, 2), end=round(end, 2), text=" ".join(w["word"] for w in words),
                    words=words)]


_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def _silent(audio: Path, seconds: float) -> bool:
    """Whether FFmpeg's silencedetect finds the part silent from start to end.
    A part it cannot check is sent."""
    need = max(0.1, seconds - 0.5)   # the part's length, less MP3 frame rounding
    try:
        result = subprocess.run(
            [ffmpeg(), "-v", "info", "-nostats", "-i", str(audio),
             "-af", f"silencedetect=noise={SILENCE_DB}:d={need:.2f}", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    log = result.stderr or ""
    starts = [float(x) for x in _SILENCE_START.findall(log)]
    ends = [float(x) for x in _SILENCE_END.findall(log)]
    if not starts or starts[0] > 0.5:
        return False
    return not ends or ends[0] >= need
