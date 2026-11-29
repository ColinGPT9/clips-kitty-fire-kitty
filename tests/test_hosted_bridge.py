"""hosted/bridge.py: the prompt long-poll between the pipeline and the page.

Answer, fail, timeout; a page that has gone stops the run with its message
and cancels it; a queued job of a gone page is cancelled before it starts; a
reloaded page is offered the prompt again; 60 long-polls at once leave a sync
route answering in under a second, with the visitor ContextVar reaching it."""

import json
import socket
import threading
import time
import urllib.request

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import cancel
from hosted import bridge, context
from llm.providers.base import LLMError

A = "a" * 32
B = "b" * 32


class _Visitor:
    """Stand-in for eng:gate's VisitorMiddleware: a pure ASGI layer that sets
    the visitor ContextVar from X-CK-Visitor."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        visitor = None
        for name, value in scope.get("headers") or []:
            if name == b"x-ck-visitor":
                visitor = value.decode()
        with context.use(visitor):
            await self.app(scope, receive, send)


def _app():
    app = FastAPI()
    app.include_router(bridge.router)

    @app.get("/hosted/session")
    def session():  # a plain def route: it runs in the threadpool
        return {"visitor": context.current()}

    app.add_middleware(_Visitor)
    return app


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    bridge.reset()
    monkeypatch.setattr(bridge, "TICK_S", 0.02)
    yield
    bridge.reset()


@pytest.fixture
def client():
    with TestClient(_app()) as c:
        yield c


def _h(visitor):
    return {"X-CK-Visitor": visitor}


class _Ask(threading.Thread):
    """bridge.ask() in its own thread, as a worker would call it."""

    def __init__(self, visitor=A, job_id=None, video_id=None, prompt="hello", **kw):
        super().__init__(daemon=True)
        self.args_ = dict(visitor=visitor, job_id=job_id, video_id=video_id, purpose="Picking clips",
                          kind="json", prompt=prompt, schema={"type": "object"}, **kw)
        self.result = self.error = None
        self.start()

    def run(self):
        try:
            visitor = self.args_.pop("visitor")
            self.result = bridge.ask(visitor, **self.args_)
        except BaseException as e:
            self.error = e


def _poll(client, visitor=A, page="page1", wait=2, take=1):
    return client.get(f"/hosted/prompts/next?wait={wait}&page={page}&take={take}", headers=_h(visitor))


def test_answer_reaches_the_waiting_call(client):
    asker = _Ask(max_output_tokens=4096)
    r = _poll(client)
    assert r.status_code == 200
    msg = r.json()
    assert msg["purpose"] == "Picking clips" and msg["kind"] == "json" and msg["prompt"] == "hello"
    assert msg["schema"] == {"type": "object"} and msg["max_output_tokens"] == 4096
    assert msg["deadline_s"] == bridge.ANSWER_S and msg["id"].startswith("p_")
    r = client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(A),
                    json={"text": '{"clips": []}', "source": "on_device", "reason": "fits", "model": "nano",
                          "ms": 1400})
    assert r.status_code == 200
    asker.join(5)
    assert asker.error is None
    assert asker.result["text"] == '{"clips": []}' and asker.result["source"] == "on_device"


def test_empty_poll_is_204(client):
    r = _poll(client, wait=0.1)
    assert r.status_code == 204


def test_fail_raises_in_the_backend(client):
    asker = _Ask()
    msg = _poll(client).json()
    client.post(f"/hosted/prompts/{msg['id']}/fail", headers=_h(A), json={"message": "quota"})
    asker.join(5)
    assert isinstance(asker.error, LLMError) and asker.error.kind == "provider_down"
    assert "quota" in asker.error.message


def test_other_visitor_can_neither_take_nor_answer(client):
    asker = _Ask()
    assert _poll(client, visitor=B, wait=0.2).status_code == 204
    msg = _poll(client).json()
    r = client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(B), json={"text": "x", "source": "in_cloud"})
    assert r.status_code == 404
    client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(A), json={"text": "x", "source": "in_cloud"})
    asker.join(5)
    assert asker.result["text"] == "x"


def test_bad_source_and_page_id_refused(client):
    _Ask()
    msg = _poll(client).json()
    r = client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(A), json={"text": "x", "source": "server"})
    assert r.status_code == 400
    assert client.get("/hosted/prompts/next?page=bad%20id", headers=_h(A)).status_code == 400
    assert client.get("/hosted/prompts/next?page=p1").status_code == 400  # no visitor


def test_taken_prompt_not_answered_times_out(client, monkeypatch):
    monkeypatch.setattr(bridge, "ANSWER_S", 0.3)
    asker = _Ask()
    _poll(client)
    asker.join(5)
    assert isinstance(asker.error, LLMError)
    assert asker.error.message == bridge.TOO_SLOW


def test_page_gone_stops_the_job_and_cancels_the_run(monkeypatch):
    monkeypatch.setattr(bridge, "START_WAIT_S", 0.3)
    monkeypatch.setattr(bridge, "PRESENT_S", 0.3)
    cancel.clear("local_gone")
    asker = _Ask(job_id=7, video_id="local_gone")  # no page ever polls
    asker.join(5)
    assert isinstance(asker.error, LLMError) and asker.error.kind == "network"
    assert asker.error.message == bridge.PAGE_GONE
    assert "Open the page again and press Retry" in bridge.PAGE_GONE
    assert cancel.is_cancelled("local_gone")
    assert bridge.note_for(7) == bridge.PAGE_GONE
    # Every later call for that job raises at once.
    t0 = time.monotonic()
    with pytest.raises(LLMError) as e:
        bridge.ask(A, job_id=7, video_id="local_gone", purpose="Writing titles", kind="json", prompt="t")
    assert e.value.message == bridge.PAGE_GONE and time.monotonic() - t0 < 0.2
    cancel.clear("local_gone")


def test_retry_asks_the_page_again(client, monkeypatch):
    """Retry runs the same job id again: the bridge forgets the gone page when
    the Worker starts it (server/jobs.py), so the retried run's prompts reach
    the page instead of stopping at once."""
    monkeypatch.setattr(bridge, "START_WAIT_S", 0.3)
    monkeypatch.setattr(bridge, "PRESENT_S", 0.3)
    cancel.clear("local_retry")
    first = _Ask(job_id=9, video_id="local_retry")
    first.join(5)
    assert first.error.message == bridge.PAGE_GONE
    cancel.clear("local_retry")  # the Worker does this when the job starts
    bridge.job_started(9, "local_retry")
    assert bridge.note_for(9) is None
    again = _Ask(job_id=9, video_id="local_retry")
    r = _poll(client)
    assert r.status_code == 200
    pid = r.json()["id"]
    client.post(f"/hosted/prompts/{pid}/answer", headers=_h(A),
                json={"text": "{}", "source": "on_device", "reason": "fits", "model": "m", "ms": 1})
    again.join(5)
    assert again.error is None
    cancel.clear("local_retry")


def test_request_thread_prompt_gone_cancels_nothing(monkeypatch):
    monkeypatch.setattr(bridge, "START_WAIT_S", 0.2)
    cancel.set_active("someone_else")
    try:
        asker = _Ask(job_id=None, video_id=None)
        asker.join(5)
        assert asker.error.message == bridge.PAGE_GONE
        assert not cancel.is_cancelled("someone_else")
    finally:
        cancel.set_active(None)


def test_user_cancel_stops_the_wait(monkeypatch):
    cancel.clear("local_c")
    asker = _Ask(job_id=3, video_id="local_c")
    time.sleep(0.1)
    cancel.request_cancel("local_c")
    asker.join(5)
    assert isinstance(asker.error, cancel.CancelledError)
    cancel.clear("local_c")


def test_waiting_behind_a_busy_page_is_not_gone(client, monkeypatch):
    """The page runs one prompt at a time and doesn't poll meanwhile: a second
    prompt waiting behind it must not be taken for a closed page."""
    monkeypatch.setattr(bridge, "PRESENT_S", 0.3)
    first = _Ask(prompt="one")
    msg = _poll(client).json()
    second = _Ask(prompt="two")
    time.sleep(0.8)
    assert second.is_alive() and first.is_alive()
    client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(A), json={"text": "1", "source": "in_cloud"})
    msg2 = _poll(client).json()
    assert msg2["prompt"] == "two"
    client.post(f"/hosted/prompts/{msg2['id']}/answer", headers=_h(A), json={"text": "2", "source": "in_cloud"})
    first.join(5)
    second.join(5)
    assert (first.result["text"], second.result["text"]) == ("1", "2")


def test_heartbeat_page_closed_mid_prompt_is_gone_quickly(client, monkeypatch):
    monkeypatch.setattr(bridge, "PRESENT_S", 0.3)
    asker = _Ask(job_id=9, video_id="local_hb")
    _poll(client, page="pg")
    r = _poll(client, page="pg", take=0)  # "still working"
    assert r.status_code == 204
    asker.join(5)  # then the tab closes: no more heartbeats
    assert asker.error.message == bridge.PAGE_GONE
    cancel.clear("local_hb")


def test_heartbeat_keeps_a_long_prompt_alive(client, monkeypatch):
    monkeypatch.setattr(bridge, "PRESENT_S", 0.3)
    asker = _Ask()
    msg = _poll(client, page="pg").json()
    for _ in range(6):
        time.sleep(0.15)
        _poll(client, page="pg", take=0)
    assert asker.is_alive()
    client.post(f"/hosted/prompts/{msg['id']}/answer", headers=_h(A), json={"text": "ok", "source": "on_device"})
    asker.join(5)
    assert asker.result["text"] == "ok"


def test_reload_is_offered_the_prompt_again(client):
    asker = _Ask()
    first = _poll(client, page="old").json()
    again = _poll(client, page="new").json()  # the visitor reloaded
    assert again["id"] == first["id"]
    # Offered at most twice.
    assert _poll(client, page="third", wait=0.2).status_code == 204
    client.post(f"/hosted/prompts/{again['id']}/answer", headers=_h(A), json={"text": "ok", "source": "in_cloud"})
    asker.join(5)
    assert asker.result["text"] == "ok"


def test_same_page_is_not_offered_its_own_prompt_twice(client):
    asker = _Ask()
    _poll(client, page="one")
    assert _poll(client, page="one", wait=0.2).status_code == 204
    bridge.reset()
    asker.join(5)


# ---- queued jobs of a gone page ----------------------------------------------------


@pytest.fixture
def db(tmp_path):
    from core.state import StateDB

    path = tmp_path / "state.db"
    StateDB(path).close()
    factory = lambda: StateDB(path)  # noqa: E731
    bridge._runtime["db"] = factory
    return factory


def _add_job(db, visitor, status="queued"):
    from core.state import _now

    d = db()
    try:
        cur = d.conn.execute(
            "INSERT INTO jobs (type, payload, status, created_at, updated_at) VALUES ('process', ?, ?, ?, ?)",
            (json.dumps({"url": "upload:local_x", "visitor": visitor}), status, _now(), _now()))
        d.conn.commit()
        return cur.lastrowid
    finally:
        d.close()


def _status(db, job_id):
    d = db()
    try:
        row = d.get_job(job_id)
        return row["status"], row["error"]
    finally:
        d.close()


def test_queued_job_of_a_gone_page_is_cancelled_before_it_starts(db):
    gone = _add_job(db, A)
    here = _add_job(db, B)
    running = _add_job(db, A, status="running")
    now = time.monotonic()
    bridge._seen(B, "pb", now + bridge.PRESENT_S + 5)
    assert bridge.sweep_queued(now) == []  # first seen now: not gone yet
    assert bridge.sweep_queued(now + bridge.PRESENT_S + 6) == [gone]
    assert _status(db, gone) == ("cancelled", bridge.PAGE_GONE)
    assert _status(db, here)[0] == "queued"
    assert _status(db, running)[0] == "running"
    assert bridge.note_for(gone) == bridge.PAGE_GONE


def test_note_lands_in_the_hosted_table(db):
    visitors = pytest.importorskip("hosted.visitors")
    d = db()
    try:
        visitors.ensure_table(d)
        visitors.add(d, A, "local_n", None)
    finally:
        d.close()
    job = _add_job(db, A)
    d = db()
    try:
        d.conn.execute("UPDATE jobs SET video_id = 'local_n' WHERE id = ?", (job,))
        d.conn.commit()
    finally:
        d.close()
    now = time.monotonic()
    bridge.sweep_queued(now)
    assert bridge.sweep_queued(now + bridge.PRESENT_S + 1) == [job]
    d = db()
    try:
        assert visitors.note_for(d, "local_n") == bridge.PAGE_GONE
    finally:
        d.close()


def test_old_pages_are_forgotten(db):
    bridge._seen(A, "p", 0.0)
    bridge.sweep_queued(bridge.FORGET_S + 10)
    assert bridge.last_poll(A) is None and (A, "p") not in bridge._pages


def test_running_job_is_found_for_its_visitor_only(db):
    job = _add_job(db, A, status="running")
    assert bridge.running_job(A) == job
    assert bridge.running_job(B) is None


def test_start_is_safe_twice(db):
    app = FastAPI()
    bridge.start(app, config={}, db=db, worker=None, data_dir=".")
    first = bridge._runtime["watcher"]
    bridge.start(app, config={}, db=db, worker=None, data_dir=".")
    assert bridge._runtime["watcher"] is first


# ---- 60 long-polls at once ----------------------------------------------------------


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_sixty_long_polls_leave_the_engine_answering():
    uvicorn = pytest.importorskip("uvicorn")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(_app(), host="127.0.0.1", port=port, log_level="warning"))
    runner = threading.Thread(target=server.run, daemon=True)
    runner.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        base = f"http://127.0.0.1:{port}"

        def get(path, visitor):
            req = urllib.request.Request(base + path, headers=_h(visitor))
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read()

        polls = [threading.Thread(target=get, args=(f"/hosted/prompts/next?wait=6&page=p{i}", f"{i:032x}"),
                                  daemon=True) for i in range(60)]
        for t in polls:
            t.start()
        time.sleep(1.0)  # all 60 waiting
        t0 = time.monotonic()
        status, body = get("/hosted/session", A)
        took = time.monotonic() - t0
        assert status == 200
        assert json.loads(body) == {"visitor": A}  # the ContextVar reaches a sync route
        assert took < 1.0
        assert all(t.is_alive() for t in polls)
        for t in polls:
            t.join(15)
    finally:
        server.should_exit = True
        runner.join(10)


# ---- the backend's answer room ---------------------------------------------------


def _backend_asks(monkeypatch, purpose):
    from llm import browser_bridge

    got = {}

    def fake_ask(visitor, **kw):
        got.update(kw)
        return {"text": "ok", "source": "in_cloud", "ms": 10}

    monkeypatch.setattr(bridge, "ask", fake_ask)
    monkeypatch.setattr(browser_bridge, "purpose_of_caller", lambda: purpose)
    with context.use(A):
        backend = browser_bridge.BrowserBackend()
    backend.generate("write it")
    return got


def test_a_written_animation_asks_for_room_so_it_goes_to_the_cloud(monkeypatch):
    from llm import browser_bridge

    got = _backend_asks(monkeypatch, "Writing an animation")
    assert got["max_output_tokens"] == browser_bridge.ANIMATION_ANSWER_TOKENS
    # The page's rule: prompt + answer over the device's 8,000 tokens goes to the cloud.
    assert got["max_output_tokens"] > 8000


def test_other_prompts_keep_their_own_answer_room(monkeypatch):
    got = _backend_asks(monkeypatch, "Picking clips")
    assert got["max_output_tokens"] is None


# ---- audio prompts (Clips Kitty Fire Kitty's speech parts) ---------------------------


def _prompt(**extra):
    return bridge.Prompt(id="p_1", visitor=A, job_id=3, video_id="v", purpose="Picking clips", kind="json",
                         prompt="hi", schema=None, max_output_tokens=None, **extra)


def test_a_text_prompt_message_has_no_audio_key():
    msg = _prompt().message()
    assert "audio" not in msg
    assert set(msg) == {"id", "job_id", "purpose", "kind", "prompt", "schema", "max_output_tokens", "deadline_s"}


def test_an_audio_prompt_carries_its_audio():
    audio = {"mime": "audio/mpeg", "data": "SUQz", "seconds": 64.0}
    msg = _prompt(audio=audio).message()
    assert msg["audio"] == audio


def test_ask_hands_the_audio_to_the_page(monkeypatch):
    seen = {}

    def answer_it():
        for _ in range(200):
            with bridge._lock:
                waiting = list(bridge._prompts.values())
            if waiting:
                p = waiting[0]
                seen["message"] = p.message()
                p.answer = {"text": "{}", "source": "in_cloud"}
                p.done.set()
                return
            time.sleep(0.01)

    bridge._seen(A, "page1", time.monotonic())
    t = threading.Thread(target=answer_it)
    t.start()
    audio = {"mime": "audio/mpeg", "data": "SUQz", "seconds": 1.0}
    got = bridge.ask(A, job_id=None, video_id=None, purpose="Transcribing speech", kind="audio",
                     prompt="p", schema={"type": "object"}, max_output_tokens=8192, audio=audio)
    t.join()
    assert got["source"] == "in_cloud"
    assert seen["message"]["kind"] == "audio" and seen["message"]["audio"] == audio
