"""App Check on every request to the hosted engine (design section 4, layer 3).

Every request must carry a valid `X-Firebase-AppCheck` token, except:
  * OPTIONS (a CORS preflight never carries custom headers; the CORS layer,
    which sits outside this one, answers it);
  * loopback requests that carry this boot's internal secret (the MCP tools);
  * exactly GET /media/{clip_id} and GET /media/preview/{clip_id}, and only
    with a valid `?t=` media token (a <video> cannot send headers).

The token is checked with Google's public keys, as
https://firebase.google.com/docs/app-check/custom-resource-backend says: keys
from the public JWKS (cached at most 6 hours, never hard-coded), RS256, the
issuer and audience with the project number (public, not a secret), header
typ JWT, and `sub` = the web app's id. No service account, no secret.

Settings (environment): CK_FIREBASE_PROJECT_NUMBER, CK_FIREBASE_APP_ID.
CK_APPCHECK_JWKS_URL may point the key fetch at a local test server, but only
at 127.0.0.1 or localhost; any other value is ignored, so production always
uses Google's keys.
"""

from __future__ import annotations

import os
import threading
import time
from urllib.parse import parse_qs, urlparse

from hosted import visitors

GOOGLE_JWKS = "https://firebaseappcheck.googleapis.com/v1/jwks"
JWKS_LIFESPAN_S = 21600  # 6 hours, the most the docs allow

REFUSED = "This page could not prove it is the real Clips Kitty Fire Kitty page. Reload it."

_client_lock = threading.Lock()
_client = None
_client_url = ""

# Tokens already checked, until they expire. Bounded; a token is about an hour.
_seen: dict[str, float] = {}
_SEEN_MAX = 5000


class AppCheckError(Exception):
    pass


def jwks_url() -> str:
    override = os.environ.get("CK_APPCHECK_JWKS_URL", "").strip()
    if override:
        host = (urlparse(override).hostname or "").lower()
        if host in ("127.0.0.1", "localhost"):
            return override
        print("Clips Kitty Fire Kitty: CK_APPCHECK_JWKS_URL is ignored: it may only point at 127.0.0.1 or localhost.")
    return GOOGLE_JWKS


def _jwks_client():
    global _client, _client_url
    import jwt

    url = jwks_url()
    with _client_lock:
        if _client is None or _client_url != url:
            _client = jwt.PyJWKClient(url, cache_keys=True, lifespan=JWKS_LIFESPAN_S)
            _client_url = url
        return _client


def reset_cache() -> None:
    """For tests: forget the key client and the checked tokens."""
    global _client, _client_url
    with _client_lock:
        _client = None
        _client_url = ""
    _seen.clear()


def verify_token(token: str) -> dict:
    """The token's claims, or AppCheckError. Blocking (the first call fetches
    the keys), so the middleware runs it in a thread."""
    import jwt

    project_number = os.environ.get("CK_FIREBASE_PROJECT_NUMBER", "").strip()
    app_id = os.environ.get("CK_FIREBASE_APP_ID", "").strip()
    if not project_number or not app_id:
        raise AppCheckError("CK_FIREBASE_PROJECT_NUMBER and CK_FIREBASE_APP_ID are not set")
    if not token:
        raise AppCheckError("no token")
    try:
        if jwt.get_unverified_header(token).get("typ") != "JWT":
            raise AppCheckError("header typ is not JWT")
        key = _jwks_client().get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=f"projects/{project_number}",
            issuer=f"https://firebaseappcheck.googleapis.com/{project_number}",
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except AppCheckError:
        raise
    except Exception as e:  # PyJWT's errors, a key fetch that failed
        raise AppCheckError(e.__class__.__name__) from e
    if claims.get("sub") != app_id:
        raise AppCheckError("sub is not this app")
    return claims


def _checked(token: str) -> bool:
    exp = _seen.get(token)
    if exp is None:
        return False
    if exp < time.time():
        _seen.pop(token, None)
        return False
    return True


def _remember(token: str, claims: dict) -> None:
    if len(_seen) >= _SEEN_MAX:
        now = time.time()
        for t in [t for t, e in _seen.items() if e < now] or list(_seen)[: _SEEN_MAX // 2]:
            _seen.pop(t, None)
    _seen[token] = float(claims.get("exp") or 0)


def media_visitor(scope) -> str | None:
    """For the media pair only: the visitor of a valid `?t=` token."""
    if scope.get("method") != "GET" or not visitors.MEDIA_PATH_RE.match(scope.get("path") or ""):
        return None
    query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
    return visitors.media_visitor((query.get("t") or [""])[0])


class AppCheckMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope.get("method") == "OPTIONS":
            return await self.app(scope, receive, send)
        if visitors.is_internal(scope):
            scope["ck_internal"] = True
            return await self.app(scope, receive, send)
        if visitors.MEDIA_PATH_RE.match(scope.get("path") or "") and scope.get("method") == "GET":
            # The media pair: a valid media token, or 401. No App Check header
            # can come from a <video> element.
            visitor = media_visitor(scope)
            if visitor is None:
                return await visitors.send_json(send, 401, {"detail": REFUSED})
            scope["ck_media_visitor"] = visitor
            return await self.app(scope, receive, send)

        token = visitors.header(scope, "x-firebase-appcheck").strip()
        if not token:
            return await visitors.send_json(send, 401, {"detail": REFUSED})
        if not _checked(token):
            import anyio.to_thread

            try:
                claims = await anyio.to_thread.run_sync(verify_token, token)
            except AppCheckError:
                return await visitors.send_json(send, 401, {"detail": REFUSED})
            _remember(token, claims)
        await self.app(scope, receive, send)
