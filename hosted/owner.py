"""Owner mode: the app's owner can post the demo's clips (design section 4).

The env file /etc/clips-kitty-fire-kitty.env (root only, 0600, written by
deploy/owner-setup.sh with nothing echoed) holds CK_OWNER_PASSPHRASE and,
only if the owner gave one, WOOPSOCIAL_API_KEY. Neither is ever in the repo,
a log or a response.

    POST /hosted/owner {passphrase}  -> {owner_token, expires_in}
                                        5 wrong tries an hour per IP
    X-CK-Owner: <token>                 sent by the page on later requests

The token is `<exp>.<mac>` over (visitor, exp), 12 h, signed with a per-boot
key, so it is good only with the visitor it was made for.

Posting: the owner's click on AI Chat's plan card uploads straight to YouTube
Shorts with YouTube's own API (POST /publish/plan/execute, owner token only,
hosted/guard.py). The YouTube sign-in is made once on the server with
deploy/youtube-connect.sh (hosted/youtube_connect.py) and lives in the
engine's own 0600 credential store under <data>/credentials, never in the
env file.

WoopSocial (optional, the desktop app's other way to post): at startup, if
WOOPSOCIAL_API_KEY is set, the key is saved through the app's own
woopsocial_service.save_key (on Linux a 0600 file under <data>/secrets) and
WoopSocial is switched on with YouTube as its platform. With no key, nothing
happens. AI Chat on the page no longer offers it.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from hosted import limits, visitors

OWNER_TOKEN_S = 12 * 3600
_OWNER_KEY = secrets.token_bytes(32)

router = APIRouter()


class OwnerIn(BaseModel):
    passphrase: str = ""


def _mac(visitor: str, exp: str) -> str:
    return hmac.new(_OWNER_KEY, f"{visitor}.{exp}".encode(), hashlib.sha256).hexdigest()


def owner_token(visitor: str, *, now: float | None = None) -> str:
    exp = str(int((now or time.time()) + OWNER_TOKEN_S))
    return f"{exp}.{_mac(visitor, exp)}"


def is_owner(visitor: str | None, token: str | None, *, now: float | None = None) -> bool:
    if not visitor or not token:
        return False
    try:
        exp, mac = str(token).split(".")
    except ValueError:
        return False
    if not exp.isdigit() or int(exp) < (now or time.time()):
        return False
    return hmac.compare_digest(mac, _mac(visitor, exp))


def scope_is_owner(scope) -> bool:
    return is_owner(scope.get("ck_visitor"), visitors.header(scope, "x-ck-owner").strip())


def request_is_owner(request: Request) -> bool:
    return scope_is_owner(request.scope)


@router.post("/hosted/owner")
def unlock(body: OwnerIn, request: Request):
    visitor = request.scope.get("ck_visitor")
    if not visitor:
        raise HTTPException(400, "Reload the page and try again.")
    ip = visitors.client_ip(request.scope)
    if not limits.peek("owner_try_ip", ip):
        raise HTTPException(429, "Too many wrong tries. Try again in an hour.")
    expected = os.environ.get("CK_OWNER_PASSPHRASE", "")
    given = body.passphrase or ""
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        limits.hit("owner_try_ip", ip)
        raise HTTPException(403, "That passphrase is not right.")
    return {"owner_token": owner_token(visitor), "expires_in": OWNER_TOKEN_S}


def setup_woopsocial(db, data_dir) -> bool:
    """Save the owner's WoopSocial key from the environment and switch
    WoopSocial on for YouTube. Prints nothing about the key itself."""
    key = os.environ.get("WOOPSOCIAL_API_KEY", "").strip()
    if not key:
        return False
    from server import woopsocial_service as service

    service.save_key(data_dir, key)
    patch = {"enabled": True, "platforms": ["youtube"]}
    pinned = os.environ.get("CK_WOOPSOCIAL_PROJECT_ID", "").strip()
    if pinned:
        patch["project_id"] = pinned
    d = db()
    try:
        service.save_settings(d, patch)
    finally:
        d.close()
    print("Clips Kitty Fire Kitty: WoopSocial is set up for the owner's YouTube.")
    return True
