"""Swear words masked in the titles, descriptions and hashtags Gemini writes
for Clips Kitty Fire Kitty, before they are saved or shown ("F*cked!").

A plain word list, no model. Whole words only (with the usual endings), so
"Scunthorpe", "class" and "assassin" are left alone. "fuck" is also masked
inside a longer word, as no ordinary word holds it ("#holyfuck"). Captions are
not touched: they stay as spoken. Only llm/browser_bridge.py calls this, for
the "Writing titles" answer, so the desktop app never runs it.
"""

from __future__ import annotations

import json
import re

_WORDS = (
    "fuck", "fucks", "fucked", "fucker", "fuckers", "fucking", "fuckin", "fuckery",
    "motherfucker", "motherfuckers", "motherfucking",
    "shit", "shits", "shitty", "shitting", "shitted", "bullshit", "horseshit",
    "bitch", "bitches", "bitching", "bitchy",
    "cunt", "cunts", "asshole", "assholes", "arsehole", "arseholes", "ass", "arse",
    "dick", "dicks", "dickhead", "dickheads", "cock", "cocks", "cocksucker",
    "bastard", "bastards", "piss", "pissed", "pissing",
    "wanker", "wankers", "twat", "twats", "prick", "pricks",
    "slut", "sluts", "whore", "whores",
    "nigger", "niggers", "nigga", "niggas", "faggot", "faggots", "fag", "fags",
    "retard", "retards", "retarded",
)
_WHOLE = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")(?![A-Za-z])",
                    re.IGNORECASE)
_INSIDE = re.compile(r"fuck", re.IGNORECASE)
_VOWELS = "aeiouAEIOU"


def _star(word: str) -> str:
    """Keep the first letter, star the first vowel after it ("F*cked", "sh*t");
    a word with none ("ass") stars its second letter."""
    for i in range(1, len(word)):
        if word[i] in _VOWELS:
            return word[:i] + "*" + word[i + 1:]
    return word[:1] + "*" + word[2:]


def mask(text: str) -> str:
    if not text:
        return text
    text = _WHOLE.sub(lambda m: _star(m.group(0)), text)
    return _INSIDE.sub(lambda m: _star(m.group(0)), text)


def _walk(value):
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [_walk(v) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v) for k, v in value.items()}
    return value


def mask_answer(text: str) -> str:
    """The "Writing titles" answer, masked. A JSON answer has every string
    value masked (keys kept) and is written back; anything else is masked as
    text."""
    if not text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return mask(text)
    cleaned = _walk(data)
    return text if cleaned == data else json.dumps(cleaned, ensure_ascii=False)
