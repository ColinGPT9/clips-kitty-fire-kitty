"""hosted/clean_words.py: swear words masked in the titles, descriptions and
hashtags Gemini writes for Clips Kitty Fire Kitty, and only there.

The bridge is a stand-in (no FastAPI needed); the desktop path is checked to
keep its words."""

import json
import sys
import types

import pytest

from hosted.clean_words import mask, mask_answer

TITLE = {"title": "Fucked! Crowd Control & a Near Miss",
         "description": "This shit went sideways, holy fucking hell.",
         "hashtags": ["#gta6", "#holyfuck", "#bullshit"]}


@pytest.mark.parametrize("word, masked", [
    ("Fucked!", "F*cked!"), ("fuck", "f*ck"), ("SHIT", "SH*T"), ("bitches", "b*tches"),
    ("ass", "a*s"), ("motherfucker", "m*therf*cker"), ("#holyfuck", "#holyf*ck"),
    ("what the fuck, man", "what the f*ck, man"),
])
def test_swear_words_are_masked(word, masked):
    assert mask(word) == masked


@pytest.mark.parametrize("text", [
    "Scunthorpe", "class", "assassin", "hello", "Classic pass", "Shitake? no: shiitake",
    "Dickens", "cocktail", "Penistone", "grass", "assess", "bass", "passage", "therapist",
    "fire retardant", "scrapped", "Mississippi", "Hancock", "Cockburn", "",
])
def test_no_false_hits_on_ordinary_words(text):
    assert mask(text) == text


def test_a_json_answer_has_every_string_masked_and_its_keys_kept():
    out = json.loads(mask_answer(json.dumps(TITLE)))
    assert out == {"title": "F*cked! Crowd Control & a Near Miss",
                   "description": "This sh*t went sideways, holy f*cking hell.",
                   "hashtags": ["#gta6", "#holyf*ck", "#b*llshit"]}


def test_a_clean_answer_comes_back_byte_for_byte():
    raw = '{"title":  "A Near Miss",\n "hashtags": ["#gta6"]}'
    assert mask_answer(raw) is raw or mask_answer(raw) == raw
    assert mask_answer("plain fuck text") == "plain f*ck text"


@pytest.fixture
def fake_bridge(monkeypatch):
    module = types.ModuleType("hosted.bridge")
    module.answer = {"text": json.dumps(TITLE), "source": "on_device", "model": "nano", "ms": 10}
    module.ask = lambda visitor, **kw: dict(module.answer)
    module.running_job = lambda visitor: 42
    import hosted

    monkeypatch.setitem(sys.modules, "hosted.bridge", module)
    monkeypatch.setattr(hosted, "bridge", module, raising=False)
    return module


def _backend():
    from hosted import context
    from llm.browser_bridge import BrowserBackend

    with context.use("a" * 32):
        return BrowserBackend()


def _call_from(module_name, fn, *args):
    scope = {"__name__": module_name, "fn": fn, "args": args}
    exec("result = fn(*args)", scope)
    return scope["result"]


def _metadata(llm):
    from analysis.metadata import generate_metadata
    from core.models import ClipCandidate

    return generate_metadata(
        ClipCandidate(start=0, end=10, score=80, hook="A near miss"),
        [type("S", (), {"start": 0, "end": 10, "text": "oh fuck that was close"})()],
        "GTA 6 heist", llm,
    )


def test_hosted_titles_are_masked_before_they_are_saved(fake_bridge, monkeypatch):
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    meta = _metadata(_backend())
    assert meta.title == "F*cked! Crowd Control & a Near Miss"
    assert "sh*t" in meta.description and "f*cking" in meta.description
    # metadata's own hashtag clean-up drops the star, which a hashtag cannot hold
    assert meta.hashtags == ["#gta6", "#holyfck", "#bllshit"]


def test_other_hosted_prompts_are_not_masked(fake_bridge, monkeypatch):
    """Picking and ranking read the transcript as spoken; only titles change."""
    monkeypatch.setenv("CLIPS_KITTY_HOSTED", "1")
    text = _call_from("analysis.highlights", _backend().generate, "prompt")
    assert json.loads(text) == TITLE


def test_the_desktop_path_keeps_its_words(monkeypatch):
    """A desktop backend (here a fake local model) is never masked."""
    monkeypatch.delenv("CLIPS_KITTY_HOSTED", raising=False)
    import hosted.clean_words as cw

    monkeypatch.setattr(cw, "mask_answer", lambda text: pytest.fail("masked on the desktop"))

    class Local:
        def generate(self, prompt, json_mode=False):
            return json.dumps(TITLE)

    meta = _metadata(Local())
    assert meta.title == "Fucked! Crowd Control & a Near Miss"
    assert "shit" in meta.description
