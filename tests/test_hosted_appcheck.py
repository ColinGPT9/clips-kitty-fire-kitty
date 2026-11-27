"""App Check on Clips Kitty Fire Kitty's hosted engine (hosted/appcheck.py, design section 4).

A locally made RS256 key, served as a JWKS from a throwaway server on
127.0.0.1 (CK_APPCHECK_JWKS_URL, which is honoured only for loopback). No
Firebase project, no network beyond this machine.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")
pytest.importorskip("starlette")
pytest.importorskip("httpx")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

PROJECT = "123456"
APP_ID = "1:123456:web:abc"
ORIGIN = "https://clips-kitty-fire-kitty.web.app"
KID = "test-key"


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


KEY = _key()
OTHER_KEY = _key()  # "another Firebase project": a key the JWKS does not list


def _jwks() -> bytes:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
    return json.dumps({"keys": [jwk]}).encode()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = _jwks()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def jwks_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1/jwks"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def env(monkeypatch, jwks_url):
    monkeypatch.setenv("CK_FIREBASE_PROJECT_NUMBER", PROJECT)
    monkeypatch.setenv("CK_FIREBASE_APP_ID", APP_ID)
    monkeypatch.setenv("CK_APPCHECK_JWKS_URL", jwks_url)
    from hosted import appcheck

    appcheck.reset_cache()
    yield
    appcheck.reset_cache()


def token(*, key=None, alg="RS256", iss=None, aud=None, sub=APP_ID, exp_in=3600, typ="JWT", kid=KID):
    now = int(time.time())
    claims = {
        "iss": iss if iss is not None else f"https://firebaseappcheck.googleapis.com/{PROJECT}",
        "aud": aud if aud is not None else [f"projects/{PROJECT}"],
        "sub": sub,
        "iat": now,
        "exp": now + exp_in,
    }
    headers = {"kid": kid, "typ": typ}
    if alg == "HS256":
        return jwt.encode(claims, "a-shared-secret-that-is-long-enough-for-hs256", algorithm="HS256", headers=headers)
    return jwt.encode(claims, key or KEY, algorithm=alg, headers=headers)


# ---- verify_token ---------------------------------------------------------------


def test_a_good_token_passes():
    from hosted import appcheck

    claims = appcheck.verify_token(token())
    assert claims["sub"] == APP_ID


@pytest.mark.parametrize("bad", [
    {"iss": "https://firebaseappcheck.googleapis.com/999"},
    {"iss": "https://securetoken.google.com/123456"},
    {"aud": ["projects/999"]},
    {"sub": "1:123456:web:other"},
    {"exp_in": -60},
    {"alg": "HS256"},
    {"typ": "at+jwt"},
    {"key": OTHER_KEY},
])
def test_bad_tokens_are_refused(bad):
    from hosted import appcheck

    with pytest.raises(appcheck.AppCheckError):
        appcheck.verify_token(token(**bad))


def test_garbage_and_empty_are_refused():
    from hosted import appcheck

    for value in ("", "not-a-jwt", "a.b.c"):
        with pytest.raises(appcheck.AppCheckError):
            appcheck.verify_token(value)


def test_no_project_settings_refuses_everything(monkeypatch):
    from hosted import appcheck

    monkeypatch.delenv("CK_FIREBASE_PROJECT_NUMBER")
    with pytest.raises(appcheck.AppCheckError):
        appcheck.verify_token(token())


@pytest.mark.parametrize("url,honoured", [
    ("http://127.0.0.1:9999/jwks", True),
    ("http://localhost:9999/jwks", True),
    ("https://evil.example.com/jwks", False),
    ("http://127.0.0.1.evil.example.com/jwks", False),
    ("http://10.0.0.5/jwks", False),
])
def test_jwks_override_is_loopback_only(monkeypatch, url, honoured):
    from hosted import appcheck

    monkeypatch.setenv("CK_APPCHECK_JWKS_URL", url)
    assert appcheck.jwks_url() == (url if honoured else appcheck.GOOGLE_JWKS)


def test_production_uses_googles_keys(monkeypatch):
    from hosted import appcheck

    monkeypatch.delenv("CK_APPCHECK_JWKS_URL")
    assert appcheck.jwks_url() == "https://firebaseappcheck.googleapis.com/v1/jwks"


# ---- the middleware, with CORS outside it ------------------------------------


@pytest.fixture
def client():
    from starlette.applications import Starlette
    from starlette.middleware.cors import CORSMiddleware
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from hosted import ALLOWED_HEADERS, appcheck

    async def ok(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[
        Route("/hosted/session", ok),
        Route("/media/{clip_id}", ok),
        Route("/media/preview/{clip_id}", ok),
        Route("/mcp", ok, methods=["POST"]),
    ])
    app.add_middleware(appcheck.AppCheckMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=[ORIGIN], allow_headers=ALLOWED_HEADERS,
                       allow_methods=["GET", "POST", "OPTIONS"])
    return TestClient(app, base_url="http://testserver")


def test_no_token_is_401_with_cors_headers(client):
    r = client.get("/hosted/session", headers={"Origin": ORIGIN})
    assert r.status_code == 401
    assert r.json()["detail"] == "This page could not prove it is the real Clips Kitty Fire Kitty page. Reload it."
    assert r.headers.get("access-control-allow-origin") == ORIGIN


def test_mcp_needs_a_token_too(client):
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp", json={}, headers={"X-Firebase-AppCheck": token()}).status_code == 200


def test_good_token_passes_and_bad_one_does_not(client):
    assert client.get("/hosted/session", headers={"X-Firebase-AppCheck": token()}).status_code == 200
    assert client.get("/hosted/session", headers={"X-Firebase-AppCheck": token(key=OTHER_KEY)}).status_code == 401


def test_preflight_passes_before_app_check(client):
    r = client.options("/hosted/session", headers={
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "x-firebase-appcheck,x-ck-visitor",
    })
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == ORIGIN


def test_media_pair_needs_a_valid_t(client):
    from hosted import visitors

    good = visitors.media_token("a" * 32)
    for path in ("/media/5", "/media/preview/5"):
        assert client.get(path).status_code == 401
        assert client.get(path + "?t=nope").status_code == 401
        assert client.get(path + "?t=" + good).status_code == 200
    # An App Check token alone does not open the media pair.
    assert client.get("/media/5", headers={"X-Firebase-AppCheck": token()}).status_code == 401
    # A media token opens nothing else.
    assert client.get("/hosted/session?t=" + good).status_code == 401


def test_expired_media_token_is_401(client):
    from hosted import visitors

    old = visitors.media_token("a" * 32, now=time.time() - 3 * 3600)
    assert client.get("/media/5?t=" + old).status_code == 401


def test_internal_secret_counts_only_from_loopback():
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from hosted import appcheck, context

    async def ok(request):
        return JSONResponse({"internal": bool(request.scope.get("ck_internal"))})

    app = Starlette(routes=[Route("/jobs", ok, methods=["POST"])])
    app.add_middleware(appcheck.AppCheckMiddleware)
    secret = {"X-CK-Internal": context.INTERNAL_SECRET}
    loop = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50001))
    outside = TestClient(app, base_url="http://testserver", client=("203.0.113.9", 50001))
    r = loop.post("/jobs", headers=secret)
    assert r.status_code == 200 and r.json() == {"internal": True}
    assert outside.post("/jobs", headers=secret).status_code == 401
    assert loop.post("/jobs", headers={"X-CK-Internal": "forged"}).status_code == 401


def test_checked_token_is_cached(client, monkeypatch):
    from hosted import appcheck

    good = token()
    assert client.get("/hosted/session", headers={"X-Firebase-AppCheck": good}).status_code == 200
    calls = []
    monkeypatch.setattr(appcheck, "verify_token", lambda t: calls.append(t) or {})
    assert client.get("/hosted/session", headers={"X-Firebase-AppCheck": good}).status_code == 200
    assert calls == []
