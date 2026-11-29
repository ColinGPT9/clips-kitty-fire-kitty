"""Clips Kitty Fire Kitty: the hosted web demo of Clips Kitty (#BuildHybridAI 2026).

Everything here is switched on by one block in server/api.py create_app, and
only when CLIPS_KITTY_HOSTED=1. Without that variable nothing in this package
is imported, and the desktop app runs exactly as before.

install() does, in this order:
  1. drops the desktop CORS and TrustedHost layers (hosted ones replace them);
  2. adds the hosted routes: session, owner, inputs, and eng:bridge's
     bridge (the prompt long-poll) and mcp_http (/mcp);
  3. adds the middleware in REVERSE of the order a request meets it, because
     Starlette's add_middleware wraps from the outside in (the one added last
     runs first): guard, visitor, App Check, CORS, TrustedHost;
  4. unpauses the queue (a new data dir starts paused, and no visitor may
     resume it: /queue/pause and /queue/resume stay 404);
  5. on startup: raises the threadpool to 80, sets the web version's words
     for posting straight to YouTube Shorts (hosted/youtube.py), saves the
     WoopSocial key and its settings if the env file has one (optional; the
     desktop app's other way to post), and starts the 24 h clean-up.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

# What the hosted modules share for the life of the process: set once by
# install(), read by the routers and middleware. Never holds a secret.
RUNTIME = SimpleNamespace(app=None, config=None, db=None, worker=None, data_dir=None)

THREADPOOL_TOKENS = 80

# The headers a page may send (section 3 of the design), and the one it reads.
ALLOWED_HEADERS = [
    "content-type", "accept", "mcp-protocol-version", "mcp-session-id", "mcp-method",
    "mcp-name", "last-event-id", "x-firebase-appcheck", "x-ck-visitor", "x-ck-owner",
]
EXPOSED_HEADERS = ["mcp-session-id"]


def allowed_origins() -> list[str]:
    """CK_ALLOWED_ORIGINS: exactly https://<project-id>.web.app and
    https://<project-id>.firebaseapp.com, comma separated."""
    return [o.strip().rstrip("/") for o in os.environ.get("CK_ALLOWED_ORIGINS", "").split(",") if o.strip()]


def allowed_hosts() -> list[str]:
    hosts = ["127.0.0.1", "localhost"]
    public = os.environ.get("CK_PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
    return hosts


def _optional(name: str):
    """eng:bridge's modules, imported if they exist yet. Any error inside an
    existing module is raised as it is; only a missing module is skipped."""
    import importlib

    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name != name:
            raise
        print(f"Clips Kitty Fire Kitty: {name} is not there yet; its routes are not installed.")
        return None


def install(app, *, config, db, worker, data_dir) -> None:
    from pathlib import Path

    from starlette.middleware.cors import CORSMiddleware
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    from core import queue
    from hosted import appcheck, cleanup, guard, inputs, owner, session, visitors

    RUNTIME.app = app
    RUNTIME.config = config
    RUNTIME.db = db
    RUNTIME.worker = worker
    RUNTIME.data_dir = Path(data_dir)

    d = db()
    try:
        visitors.ensure_table(d)
        # Section 4, S2: a new data dir starts paused and the Worker claims
        # nothing while paused. The demo has no Resume button anyone can press.
        queue.set_paused(d, False)
    finally:
        d.close()

    # 1. The desktop layers answer only 127.0.0.1 and the Vite dev origin.
    app.user_middleware = [
        m for m in app.user_middleware if m.cls not in (CORSMiddleware, TrustedHostMiddleware)
    ]

    # 2. Routes.
    app.include_router(session.router)
    app.include_router(owner.router)
    app.include_router(inputs.router)
    for name in ("hosted.bridge", "hosted.mcp_http"):
        module = _optional(name)
        if module is not None:
            app.include_router(module.router)
            module.start(app, config=config, db=db, worker=worker, data_dir=data_dir)

    # 3. Middleware, innermost first.
    app.add_middleware(guard.GuardMiddleware)
    app.add_middleware(visitors.VisitorMiddleware)
    app.add_middleware(appcheck.AppCheckMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins(),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=ALLOWED_HEADERS,
        expose_headers=EXPOSED_HEADERS,
        allow_credentials=False,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())

    async def _hosted_startup() -> None:
        import anyio.to_thread

        anyio.to_thread.current_default_thread_limiter().total_tokens = THREADPOOL_TOKENS
        from hosted import youtube

        youtube.setup()
        owner.setup_woopsocial(db, RUNTIME.data_dir)
        cleanup.start(app, db=db, data_dir=RUNTIME.data_dir)

    async def _hosted_shutdown() -> None:
        cleanup.stop()

    app.router.add_event_handler("startup", _hosted_startup)
    app.router.add_event_handler("shutdown", _hosted_shutdown)
    print("Clips Kitty Fire Kitty: hosted mode is on.")
