"""The bridge between the pipeline's prompts and the visitor's open page.

BrowserBackend (llm/browser_bridge.py) puts a prompt here and waits. The
visitor's page long-polls GET /hosted/prompts/next, runs the prompt through
Firebase AI Logic (on the device when it fits, in the cloud otherwise) and
posts the answer, or a failure, back. The server never calls a model.

Transport: a fetch long-poll, not SSE, because EventSource cannot send the
App Check header every request must carry.

Threads, so nothing deadlocks:
  - the long-poll is `async def` and waits on an asyncio.Event per waiting
    poll, which a worker or request thread sets through
    loop.call_soon_threadsafe. A waiting poll holds no threadpool thread.
  - the backend blocks its own worker or request thread on a
    threading.Event, never the event loop.

When the page closes, its polls stop. A prompt nobody takes for PRESENT_S
means the page is gone: the waiting call, and every later call for that job,
raise at once with PAGE_GONE, and the run is cancelled so it stops at its next
check rather than carrying on with plain titles. A queued job whose page has
been gone that long is cancelled before it starts, so it never holds up the
line. Retry is the existing POST /jobs/{id}/retry.

Prompts, answers and pages live in memory only. Nothing about a prompt is
logged here: the backend logs its purpose and length, never its text.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from llm.providers.base import LLMError

# ---- timing (plain numbers, seconds) ----------------------------------------------

PRESENT_S = 60      # the page counts as open if it polled in the last minute
START_WAIT_S = 60   # a job's prompt made while the page is away waits this long for it
ANSWER_S = 300      # from the moment a page takes a prompt to its answer
POLL_MAX_S = 25     # the longest a single long-poll waits
MAX_OFFERS = 2      # a prompt is offered to at most two page loads
WATCH_S = 5         # how often queued jobs are checked for a page that is gone
TICK_S = 0.25       # how often a waiting backend looks up from its wait
FORGET_S = 6 * 3600  # a visitor's pages are forgotten this long after their last poll

PAGE_GONE = (
    "Stopped: the Clips Kitty Fire Kitty page was closed, and Gemini runs in that page. "
    "Open the page again and press Retry."
)
TOO_SLOW = "Gemini took too long to answer. Press Retry to try again."
FAILED = "Gemini couldn't answer, even in the cloud. Press Retry to try again."

SOURCES = ("on_device", "in_cloud")
_PAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TEXT_MAX = 2_000_000   # an answer, in characters (a written animation is the longest)


@dataclass
class Prompt:
    id: str
    visitor: str
    job_id: int | None
    video_id: str | None
    purpose: str
    kind: str
    prompt: str
    schema: dict | None
    max_output_tokens: int | None
    created: float = field(default_factory=time.monotonic)
    taken_by: str | None = None
    taken_at: float = 0.0
    offers: int = 0
    done: threading.Event = field(default_factory=threading.Event)
    answer: dict | None = None
    error: str | None = None
    # kind "audio" only: {"mime": "audio/mpeg", "data": <base64>, "seconds": <float>}
    audio: dict | None = None

    def message(self) -> dict:
        msg = {
            "id": self.id, "job_id": self.job_id, "purpose": self.purpose, "kind": self.kind,
            "prompt": self.prompt, "schema": self.schema,
            "max_output_tokens": self.max_output_tokens, "deadline_s": ANSWER_S,
        }
        if self.audio is not None:   # a text prompt's message stays exactly as it was
            msg["audio"] = self.audio
        return msg


_lock = threading.Lock()
_prompts: dict[str, Prompt] = {}
_last_poll: dict[str, float] = {}                    # visitor -> when a page of theirs last polled
_pages: dict[tuple[str, str], float] = {}            # (visitor, page id) -> when it first polled
_waiters: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_gone_jobs: dict[int, str] = {}                      # job id -> why it stopped
_queued_seen: dict[int, float] = {}                  # queued job id -> when the watcher first saw it
_notes: dict[int, str] = {}                          # job id -> the message the page shows for it
_heartbeats: set[tuple[str, str]] = set()            # (visitor, page id) that say "still working"

_runtime = {"db": None, "watcher": None, "stop": None}


# ---- presence -------------------------------------------------------------------


def _seen(visitor: str, page_id: str, now: float) -> None:
    with _lock:
        _last_poll[visitor] = now
        _pages.setdefault((visitor, page_id), now)


def last_poll(visitor: str) -> float | None:
    with _lock:
        return _last_poll.get(visitor)


def present(visitor: str, now: float | None = None) -> bool:
    """Whether a page of this visitor's polled in the last PRESENT_S."""
    now = time.monotonic() if now is None else now
    seen = last_poll(visitor)
    return seen is not None and now - seen <= PRESENT_S


def _busy(visitor: str, now: float) -> bool:
    """Whether a page of this visitor's has taken a prompt and is still within
    ANSWER_S of it. The page runs one prompt at a time and does not poll while
    it does, so a prompt waiting behind it is not a sign the page has gone."""
    with _lock:
        return any(p.visitor == visitor and p.taken_by is not None and not p.done.is_set()
                   and now - p.taken_at < ANSWER_S for p in _prompts.values())


def note_for(job_id: int) -> str | None:
    """The bridge's own word on a job it stopped (shown in place of the plain
    'cancelled'), or None."""
    with _lock:
        return _notes.get(job_id)


def _wake(visitor: str) -> None:
    """Wake every long-poll this visitor has waiting. Safe from any thread."""
    with _lock:
        waiting = list(_waiters.get(visitor, ()))
    for loop, event in waiting:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass  # that loop is closed: its poll is gone with it


# ---- the backend's half ---------------------------------------------------------


def _db():
    factory = _runtime["db"]
    return factory() if callable(factory) else None


def running_job(visitor: str) -> int | None:
    """The id of the process job running now, if it is this visitor's."""
    try:
        d = _db()
    except Exception:
        return None
    if d is None:
        return None
    try:
        row = d.conn.execute(
            "SELECT id, payload FROM jobs WHERE status = 'running' AND type = 'process' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        d.close()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"] or "{}")
    except ValueError:
        return None
    return int(row["id"]) if payload.get("visitor") == visitor else None


def _write_note(job_id: int, video_id: str | None, message: str) -> None:
    """Keep the message for the page: in memory, and in the hosted table's
    note column (hosted/visitors.py hosted_owners, read by video id), which
    the page shows in place of the plain "Cancelled by user"."""
    with _lock:
        _notes[job_id] = message
    try:
        d = _db()
    except Exception:
        return
    if d is None:
        return
    try:
        d.conn.execute(
            "UPDATE hosted_owners SET note = ? WHERE job_id = ? OR (video_id != '' AND video_id = ?)",
            (message, job_id, video_id or ""),
        )
        d.conn.commit()
    except Exception:
        pass  # no hosted table yet: the in-memory note is enough
    finally:
        d.close()


def job_started(job_id: int | None, video_id: str | None = None) -> None:
    """A job (or a Retry of it) starts: forget that its page had gone, so the
    retried run asks the page again instead of stopping at once. Called by
    the Worker (server/jobs.py) in hosted mode."""
    if job_id is None:
        return
    with _lock:
        had = _gone_jobs.pop(job_id, None)
        _notes.pop(job_id, None)
    if had:
        _write_note(job_id, video_id, "")  # the hosted table's note too
        with _lock:
            _notes.pop(job_id, None)


def _page_gone(p: Prompt) -> LLMError:
    """Mark the job stopped and cancel its run. The page shows PAGE_GONE."""
    if p.job_id is not None:
        with _lock:
            _gone_jobs[p.job_id] = PAGE_GONE
        _write_note(p.job_id, p.video_id, PAGE_GONE)
    if p.video_id:
        from core import cancel

        cancel.request_cancel(p.video_id)
    return LLMError("network", PAGE_GONE)


def ask(visitor: str, *, job_id: int | None, video_id: str | None, purpose: str, kind: str,
        prompt: str, schema: dict | None = None, max_output_tokens: int | None = None,
        audio: dict | None = None) -> dict:
    """Hand one prompt to the visitor's page and wait for its answer.

    audio: with kind "audio", one part of the video's sound for cloud Gemini
    to transcribe ({"mime", "data" in base64, "seconds"}).

    Returns {text, source, reason, model, ms}. Raises LLMError: PAGE_GONE when
    the page has gone, the page's own message when even the cloud failed,
    TOO_SLOW when a taken prompt is not answered in ANSWER_S. Raises
    core.cancel.CancelledError if the run is cancelled while it waits."""
    from core import cancel

    if job_id is not None:
        with _lock:
            gone = _gone_jobs.get(job_id)
        if gone:
            raise LLMError("network", gone)

    p = Prompt(id="p_" + secrets.token_hex(12), visitor=visitor, job_id=job_id, video_id=video_id,
               purpose=purpose, kind=kind, prompt=prompt, schema=schema,
               max_output_tokens=max_output_tokens, audio=audio)
    # Made while the page is away (not polled in PRESENT_S): it gets
    # START_WAIT_S to come back from the moment the prompt is made.
    first_wait = PRESENT_S if present(visitor, p.created) else START_WAIT_S
    with _lock:
        _prompts[p.id] = p
    _wake(visitor)
    try:
        while not p.done.wait(TICK_S):
            if video_id and cancel.is_cancelled(video_id):
                raise cancel.CancelledError(video_id)
            now = time.monotonic()
            with _lock:
                taken_by, taken_at = p.taken_by, p.taken_at
            if taken_by is None:
                seen = last_poll(visitor) or 0.0
                waited = now - max(seen, p.created)
                if waited >= (first_wait if seen < p.created else PRESENT_S) and not _busy(visitor, now):
                    raise _page_gone(p)
            elif (visitor, taken_by) in _heartbeats and not present(visitor, now):
                # This page says "still working" while it runs a prompt
                # (take=0), and has stopped saying it: it has gone.
                raise _page_gone(p)
            elif now - taken_at >= ANSWER_S:
                if not present(visitor, now):
                    raise _page_gone(p)
                raise LLMError("provider_down", TOO_SLOW)
        if p.error is not None:
            raise LLMError("provider_down", p.error)
        return dict(p.answer or {})
    finally:
        with _lock:
            _prompts.pop(p.id, None)


def _take(visitor: str, page_id: str, now: float) -> Prompt | None:
    """The next prompt for this page, marked as taken by it.

    A prompt taken by one page load and not answered is offered again at once
    to a newer one (the visitor reloaded), at most MAX_OFFERS times in all."""
    with _lock:
        first_seen = _pages.get((visitor, page_id), now)
        mine = sorted((p for p in _prompts.values() if p.visitor == visitor and not p.done.is_set()),
                      key=lambda p: p.created)
        for p in mine:
            fresh = p.taken_by is None
            reloaded = (p.taken_by is not None and p.taken_by != page_id
                        and first_seen >= p.taken_at and p.offers < MAX_OFFERS)
            if fresh or reloaded:
                p.taken_by, p.taken_at, p.offers = page_id, now, p.offers + 1
                return p
    return None


# ---- queued jobs of a page that has gone ------------------------------------------


def sweep_queued(now: float | None = None) -> list[int]:
    """Cancel each queued job whose visitor's page has been gone for more
    than PRESENT_S, before it starts. Returns the ids cancelled."""
    now = time.monotonic() if now is None else now
    try:
        d = _db()
    except Exception:
        return []
    if d is None:
        return []
    stopped: list[tuple[int, str]] = []
    try:
        from core.state import _now

        rows = d.conn.execute(
            "SELECT * FROM jobs WHERE status = 'queued' AND type = 'process'"
        ).fetchall()
        alive = set()
        for row in rows:
            job_id = int(row["id"])
            alive.add(job_id)
            try:
                visitor = json.loads(row["payload"] or "{}").get("visitor")
            except ValueError:
                continue
            if not visitor:
                continue
            with _lock:
                first = _queued_seen.setdefault(job_id, now)
                seen = _last_poll.get(visitor) or 0.0
            if now - max(seen, first) <= PRESENT_S:
                continue
            # Only while it is still queued: the worker may claim it meanwhile.
            cur = d.conn.execute(
                "UPDATE jobs SET status = 'cancelled', error = ?, interrupted = 0, finished_at = ?, "
                "updated_at = ? WHERE id = ? AND status = 'queued'",
                (PAGE_GONE, _now(), _now(), job_id),
            )
            d.conn.commit()
            if cur.rowcount:
                keys = row.keys()
                stopped.append((job_id, (row["video_id"] if "video_id" in keys else "") or ""))
        with _lock:
            for job_id in list(_queued_seen):
                if job_id not in alive:
                    _queued_seen.pop(job_id, None)
            # Pages of visitors not seen for FORGET_S: forgotten, so memory
            # does not grow with every page load over three weeks of judging.
            old = {v for v, at in _last_poll.items() if now - at > FORGET_S}
            for v in old:
                _last_poll.pop(v, None)
            for key in [k for k in _pages if k[0] in old]:
                _pages.pop(key, None)
                _heartbeats.discard(key)
    finally:
        d.close()
    for job_id, video_id in stopped:
        _write_note(job_id, video_id, PAGE_GONE)
    if stopped:
        try:
            from server.events import broadcaster

            broadcaster.publish({"type": "queue"})
        except Exception:
            pass
    return [job_id for job_id, _ in stopped]


def _watch(stop: threading.Event) -> None:
    while not stop.wait(WATCH_S):
        try:
            sweep_queued()
        except Exception as e:  # housekeeping must never take down the engine
            print(f"Clips Kitty Fire Kitty: queued-job check failed: {e}")


# ---- routes ---------------------------------------------------------------------

router = APIRouter()


def _visitor() -> str:
    from hosted import context

    visitor = context.current()
    if not visitor:
        raise HTTPException(400, "No visitor id.")
    return visitor


@router.get("/hosted/prompts/next")
async def next_prompt(wait: float = POLL_MAX_S, page: str = "", take: int = 1):
    """Wait up to `wait` seconds (at most POLL_MAX_S) for this visitor's next
    prompt: 200 with it, or 204. Every call says "this visitor's page is here".

    take=0 is the page's "still working" while it runs a prompt (send it every
    15 s or so): 204 at once, no prompt handed out. A page that sends it is
    noticed gone PRESENT_S after it stops, even in the middle of a prompt;
    without it, a taken prompt waits out ANSWER_S."""
    visitor = _visitor()
    if not _PAGE_ID.fullmatch(page or ""):
        raise HTTPException(400, "No page id.")
    if not take:
        _seen(visitor, page, time.monotonic())
        with _lock:
            _heartbeats.add((visitor, page))
        return Response(status_code=204)
    loop = asyncio.get_running_loop()
    deadline = time.monotonic() + max(0.0, min(float(wait), POLL_MAX_S))
    while True:
        now = time.monotonic()
        _seen(visitor, page, now)
        p = _take(visitor, page, now)
        if p is not None:
            return JSONResponse(p.message())
        left = deadline - now
        if left <= 0:
            return Response(status_code=204)
        event = asyncio.Event()
        entry = (loop, event)
        with _lock:
            _waiters.setdefault(visitor, []).append(entry)
        try:
            await asyncio.wait_for(event.wait(), timeout=left)
        except asyncio.TimeoutError:
            pass
        finally:
            with _lock:
                waiting = _waiters.get(visitor) or []
                if entry in waiting:
                    waiting.remove(entry)
                if not waiting:
                    _waiters.pop(visitor, None)


class AnswerIn(BaseModel):
    text: str
    source: str
    reason: str = ""
    model: str = ""
    ms: float | None = None


class FailIn(BaseModel):
    message: str = ""


def _own_prompt(prompt_id: str) -> Prompt:
    visitor = _visitor()
    with _lock:
        p = _prompts.get(prompt_id)
    if p is None or p.visitor != visitor or p.done.is_set():
        raise HTTPException(404, "No such prompt.")
    return p


def _plain(text: str, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


@router.post("/hosted/prompts/{prompt_id}/answer")
async def answer_prompt(prompt_id: str, body: AnswerIn):
    p = _own_prompt(prompt_id)
    if body.source not in SOURCES:
        raise HTTPException(400, "source is on_device or in_cloud.")
    if len(body.text) > _TEXT_MAX:
        raise HTTPException(413, "That answer is too long.")
    ms = body.ms if isinstance(body.ms, (int, float)) and body.ms >= 0 else None
    p.answer = {"text": body.text, "source": body.source, "reason": _plain(body.reason, 80),
                "model": _plain(body.model, 80), "ms": ms}
    p.done.set()
    return {"ok": True}


@router.post("/hosted/prompts/{prompt_id}/fail")
async def fail_prompt(prompt_id: str, body: FailIn):
    p = _own_prompt(prompt_id)
    message = _plain(body.message, 300)
    p.error = f"{FAILED} ({message})" if message else FAILED
    p.done.set()
    return {"ok": True}


# ---- start ----------------------------------------------------------------------


def start(app, *, config, db, worker, data_dir) -> None:
    """Remember the database and start the queued-job check. Safe to call twice."""
    _runtime["db"] = db
    if _runtime["watcher"] is not None and _runtime["watcher"].is_alive():
        return
    stop = threading.Event()
    watcher = threading.Thread(target=_watch, args=(stop,), daemon=True, name="hosted-bridge-watch")
    _runtime["stop"], _runtime["watcher"] = stop, watcher
    watcher.start()

    def _stop() -> None:
        stop.set()

    try:
        app.router.add_event_handler("shutdown", _stop)
    except Exception:
        pass


def reset() -> None:
    """Forget everything (tests)."""
    if _runtime["stop"] is not None:
        _runtime["stop"].set()
    _runtime.update(db=None, watcher=None, stop=None)
    with _lock:
        for p in _prompts.values():
            p.done.set()
        _prompts.clear()
        _last_poll.clear()
        _pages.clear()
        _waiters.clear()
        _gone_jobs.clear()
        _queued_seen.clear()
        _notes.clear()
        _heartbeats.clear()
