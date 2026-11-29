"""Gemini in your browser: the LLM backend of Clips Kitty Fire Kitty, the web version.

The server never calls a generative model itself. Every prompt the pipeline
already makes is handed to the visitor's open page (hosted/bridge.py), the
page runs it through Firebase AI Logic (Gemini Nano on the device in Chrome
when it fits, cloud Gemini otherwise), and the answer comes back here. So the
pipeline is unchanged: it talks to an LLMBackend, as it always has.

Only the hosted engine (CLIPS_KITTY_HOSTED=1, config `browser/gemini`) makes
one of these. The desktop app never does.
"""

import sys
import threading
import time

from llm.base import LLMBackend
from llm.providers.base import LLMError

NO_PAGE = "Gemini in your browser needs the Clips Kitty Fire Kitty page open."

# What the page shows beside the badge, from the module that asked. The first
# frame outside llm/ decides it.
PURPOSES = {
    "analysis.highlights": "Picking clips",
    "analysis.fusion": "Ranking clips",
    "analysis.intent": "Reading your request",
    "analysis.metadata": "Writing titles",
    "video.hyperframes": "Writing an animation",
}
DEFAULT_PURPOSE = "Thinking"

# A written animation is a whole HTML document: room for it, which also sends
# it to cloud Gemini by the page's budget rule (prompt + answer over the
# device's 8,000 tokens), as the design expects.
ANIMATION_ANSWER_TOKENS = 8192

WHERE = {"on_device": "on your device", "in_cloud": "in the cloud"}


def purpose_of_caller() -> str:
    """The purpose label for the code that called generate()."""
    frame = sys._getframe(1)
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module != "llm" and not module.startswith("llm."):
            return PURPOSES.get(module, DEFAULT_PURPOSE)
        frame = frame.f_back
    return DEFAULT_PURPOSE


def _job_of_this_thread(visitor: str) -> tuple[int | None, str | None]:
    """(job id, video id) when this backend is made by the pipeline worker
    for this visitor's job; (None, None) for a request thread (a written
    animation), where there is no job to stop if the page goes."""
    if threading.current_thread().name != "pipeline-worker":
        return None, None
    from core import cancel
    from hosted import bridge

    return bridge.running_job(visitor), cancel.active_video()


class BrowserBackend(LLMBackend):
    supports_schema = True

    def __init__(self, model: str = "gemini"):
        from hosted import context

        self._model = model or "gemini"
        # Read once, here. The worker makes the backend in the job's thread
        # (inside context.use(visitor)), and the metadata and render pools
        # reuse this instance, so the visitor carries into their threads.
        self.visitor = context.current()
        self.job_id, self.video_id = (None, None)
        if self.visitor:
            self.job_id, self.video_id = _job_of_this_thread(self.visitor)

    @property
    def name(self) -> str:
        return f"browser/{self._model}"

    def sees_images(self) -> bool:
        return False

    def chat(self, messages, tools):
        raise NotImplementedError("The AI Chat box runs in the Clips Kitty Fire Kitty page, not on the server.")

    def generate(self, prompt: str, *, json_mode: bool = False, schema: dict | None = None,
                 max_tokens: int | None = None) -> str:
        from hosted import bridge

        if not self.visitor:
            raise LLMError("not_configured", NO_PAGE)
        purpose = purpose_of_caller()
        if max_tokens is None and purpose == PURPOSES["video.hyperframes"]:
            max_tokens = ANIMATION_ANSWER_TOKENS
        # The length and the purpose, never the prompt itself.
        print(f"      Gemini in your browser: {purpose}, a prompt of {len(prompt)} characters")
        started = time.monotonic()
        answer = bridge.ask(
            self.visitor,
            job_id=self.job_id,
            video_id=self.video_id,
            purpose=purpose,
            kind="json" if json_mode else "text",
            prompt=prompt,
            schema=schema if json_mode else None,
            max_output_tokens=max_tokens,
        )
        seconds = answer.get("ms")
        seconds = round(seconds / 1000) if isinstance(seconds, (int, float)) else round(time.monotonic() - started)
        where = WHERE.get(answer.get("source") or "", "in the browser")
        reason = f" ({answer['reason']})" if answer.get("reason") else ""
        print(f"      Gemini answered {where} in {seconds} s: {purpose}{reason}")
        text = answer.get("text") or ""
        if purpose == PURPOSES["analysis.metadata"]:
            # Titles, descriptions and hashtags are shown on the page and
            # posted: swear words masked ("F*cked!"). Captions stay as spoken.
            from hosted.clean_words import mask_answer

            text = mask_answer(text)
        return text
