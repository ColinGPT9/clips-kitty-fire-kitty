"""The owner's YouTube sign-in for Clips Kitty Fire Kitty, done once on the server.

    sudo bash deploy/youtube-connect.sh

The server has no browser, so this uses Google's OAuth 2.0 flow for TVs and
Limited Input devices (developers.google.com/identity/protocols/oauth2/
limited-input-device). Google lists https://www.googleapis.com/auth/youtube
among that flow's allowed scopes, and youtube.upload is not on that list, so
this asks for the youtube scope, which includes uploading.

  1. It asks for the OAuth client ID and client secret of a
     "TVs and Limited Input devices" client. Nothing typed is shown, and it
     stops if it cannot hide what is typed. On a reconnect, Enter reuses the
     saved client.
  2. It asks Google for a code and prints the address and the code.
  3. The owner opens the address on his PC, types the code, picks his
     channel and allows it. This waits meanwhile.
  4. It saves the client and the sign-in in the engine's own credential store
     (core/secrets: a 0600 file under <data dir>/credentials, readable by the
     engine's user only), turns YouTube posting on (public) and prints the
     connected channel's title. It never prints a token or the secret.

It talks to Google with plain HTTPS requests (requests), so the tests give it
a stand-in token endpoint. Run as the engine's user (the shell script does
that), never as root, so the files belong to the engine.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
SCOPE = "https://www.googleapis.com/auth/youtube"
DEFAULT_DATA_DIR = "/var/lib/clips-kitty-fire-kitty"
TIMEOUT_S = 30


class ConnectError(Exception):
    """A step failed. The message is plain words, with no secret in it."""


def _post(http, url: str, data: dict):
    try:
        return http.post(url, data=data, timeout=TIMEOUT_S)
    except Exception as e:
        raise ConnectError(f"Could not reach Google ({type(e).__name__}). Check the server's network.") from None


def _json(response) -> dict:
    try:
        body = response.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def device_code(http, client_id: str) -> dict:
    """Step 2: Google's device code, user code and verification address."""
    r = _post(http, DEVICE_URL, {"client_id": client_id, "scope": SCOPE})
    body = _json(r)
    if r.status_code != 200 or not body.get("device_code"):
        error = str(body.get("error") or r.status_code)
        if error in ("invalid_client", "unauthorized_client", "invalid_request"):
            raise ConnectError(
                "Google did not accept that client ID for this sign-in. Make an OAuth client of the "
                "type \"TVs and Limited Input devices\" and use its ID."
            )
        if error == "invalid_scope":
            raise ConnectError("Google did not allow the YouTube scope for this client.")
        raise ConnectError(f"Google did not give a code ({error}).")
    return body


def wait_for_token(http, client_id: str, client_secret: str, code: dict, *,
                   sleep=time.sleep, clock=time.monotonic) -> dict:
    """Step 3: ask Google every few seconds until the owner allows it."""
    interval = max(1, int(code.get("interval") or 5))
    deadline = clock() + int(code.get("expires_in") or 1800)
    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "device_code": code["device_code"],
        "grant_type": DEVICE_GRANT,
    }
    while clock() < deadline:
        sleep(interval)
        r = _post(http, TOKEN_URL, data)
        body = _json(r)
        if r.status_code == 200 and body.get("access_token"):
            return body
        error = str(body.get("error") or "")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        if error == "access_denied":
            raise ConnectError("The sign-in was not allowed on Google's page. Run it again and press Allow.")
        if error in ("expired_token", "invalid_grant"):
            raise ConnectError("The code expired before it was used. Run it again.")
        if error in ("invalid_client", "unauthorized_client"):
            raise ConnectError("Google did not accept that client ID and secret together. Check the secret.")
        raise ConnectError(f"Google refused the sign-in ({error or r.status_code}).")
    raise ConnectError("The code expired before it was used. Run it again.")


def channel_of(http, access_token: str) -> dict:
    """Which channel the sign-in is for (1 quota unit)."""
    try:
        r = http.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                     headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT_S)
    except Exception as e:
        raise ConnectError(f"Could not reach YouTube ({type(e).__name__}).") from None
    body = _json(r)
    if r.status_code == 403:
        raise ConnectError("YouTube refused: turn on YouTube Data API v3 in the Google Cloud project, then run it again.")
    if r.status_code != 200:
        raise ConnectError(f"YouTube did not say which channel this is ({r.status_code}).")
    items = body.get("items") or []
    if not items:
        raise ConnectError("That Google account has no YouTube channel.")
    snippet = items[0].get("snippet") or {}
    return {"id": str(items[0]["id"]), "title": str(snippet.get("title") or ""),
            "handle": str(snippet.get("customUrl") or "")}


def authorized_user(client_id: str, client_secret: str, token: dict, *, now: datetime | None = None) -> dict:
    """Google's authorized-user JSON, the form publish/youtube_shorts.py
    loads with Credentials.from_authorized_user_info."""
    now = now or datetime.now(timezone.utc)
    expiry = now + timedelta(seconds=int(token.get("expires_in") or 3600))
    scopes = str(token.get("scope") or SCOPE).split()
    return {
        "token": token["access_token"],
        "refresh_token": token.get("refresh_token") or "",
        "token_uri": TOKEN_URL,
        "client_id": client_id,
        "client_secret": client_secret,
        "scopes": scopes,
        "expiry": expiry.replace(tzinfo=None, microsecond=0).isoformat() + "Z",
    }


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def save(data_dir: Path, client_id: str, client_secret: str, token: dict, channel: dict, *,
         testing: bool = True) -> str:
    """Step 4: the client and the sign-in into the credential store, the
    channel as the only connected one, YouTube posting on and public.
    Returns when the sign-in ends ("" when no end is known)."""
    from core import secrets
    from core.state import StateDB
    from hosted import youtube
    from publish.oauth import client_config
    from publish.youtube_shorts import CLIENT_SECRET, CONNECT_SCOPES, TOKEN_SECRET, covers, token_name_for
    from server import youtube_service as service

    user = authorized_user(client_id, client_secret, token)
    if not user["refresh_token"]:
        raise ConnectError("Google gave no lasting sign-in. Run it again.")
    if not covers(user["scopes"], CONNECT_SCOPES):
        raise ConnectError("The sign-in does not allow uploading. Run it again and allow every permission asked.")

    data_dir = Path(data_dir)
    _private_dir(data_dir / "credentials")
    secrets.save(data_dir, CLIENT_SECRET, client_config(client_id, client_secret))
    secrets.save(data_dir, token_name_for(channel["id"]), user)

    d = StateDB(data_dir / "state.db")
    try:
        # One channel on the web version: the one just signed in.
        for account in service.load_accounts(d):
            if account["id"] != channel["id"]:
                name = TOKEN_SECRET if account.get("legacy_token") else token_name_for(account["id"])
                secrets.wipe(data_dir, name)
                service.remove_account(d, account["id"])
        service.add_account(d, channel, user["scopes"])
        service.set_default_account(d, channel["id"])
        service.remember_channel(d, channel)
        service.save_settings(d, {"enabled": True, "privacy": "public", "made_for_kids": False})
        return youtube.record_sign_in(d, refresh_expires_in=token.get("refresh_token_expires_in"),
                                      testing=testing)
    finally:
        d.close()


def _ask(ask, prompt: str) -> str:
    value = (ask(prompt) or "").strip()
    if not value or any(c.isspace() for c in value):
        raise ConnectError("That was empty or had spaces in it.")
    return value


def saved_client(data_dir: Path) -> tuple[str, str] | None:
    """The client ID and secret saved by an earlier sign-in, or None."""
    from core import secrets
    from publish.youtube_shorts import CLIENT_SECRET

    stored = secrets.load(Path(data_dir), CLIENT_SECRET) or {}
    client = stored.get("installed") or stored.get("web") or {}
    client_id, client_secret = str(client.get("client_id") or ""), str(client.get("client_secret") or "")
    return (client_id, client_secret) if client_id and client_secret else None


def _ask_client(ask, out, data_dir: Path) -> tuple[str, str]:
    """Step 1. On a reconnect, Enter at the client ID reuses the saved client."""
    saved = saved_client(data_dir)
    if saved is not None:
        out("Press Enter to reuse the saved client, or paste a new client ID.")
        typed = (ask("OAuth client ID (TVs and Limited Input devices): ") or "").strip()
        if not typed:
            return saved
        if any(c.isspace() for c in typed):
            raise ConnectError("That was empty or had spaces in it.")
        return typed, _ask(ask, "OAuth client secret: ")
    return (_ask(ask, "OAuth client ID (TVs and Limited Input devices): "),
            _ask(ask, "OAuth client secret: "))


def main(argv=None, *, http=None, ask=getpass.getpass, out=print, sleep=time.sleep,
         clock=time.monotonic) -> int:
    parser = argparse.ArgumentParser(prog="python -m hosted.youtube_connect")
    parser.add_argument("--data-dir", default=os.environ.get("CLIPS_STUDIO_DATA_DIR") or DEFAULT_DATA_DIR)
    parser.add_argument("--production", action="store_true",
                        help="the consent screen is In production, so the sign-in has no 7-day end")
    args = parser.parse_args(argv)
    os.umask(0o077)
    if http is None:
        import requests

        http = requests.Session()
    try:
        out("Nothing shows on screen while you type. That is normal.")
        with warnings.catch_warnings():
            # getpass falls back to reading stdin, with what is typed shown on
            # screen, when it cannot open the terminal. Stop instead.
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                client_id, client_secret = _ask_client(ask, out, Path(args.data_dir))
            except getpass.GetPassWarning:
                raise ConnectError("Run it from an SSH terminal.") from None
        code = device_code(http, client_id)
        out("")
        out(f"On your PC, open {code.get('verification_url') or code.get('verification_uri')}")
        out(f"and type this code: {code.get('user_code')}")
        out("Pick your YouTube channel and press Allow. Waiting here...")
        token = wait_for_token(http, client_id, client_secret, code, sleep=sleep, clock=clock)
        channel = channel_of(http, token["access_token"])
        ends = save(Path(args.data_dir), client_id, client_secret, token, channel,
                    testing=not args.production)
    except ConnectError as e:
        out(f"Nothing was saved: {e}")
        return 1
    except KeyboardInterrupt:
        out("Stopped. Nothing was saved.")
        return 1
    out("")
    out(f"Connected to the YouTube channel \"{channel['title'] or channel['id']}\".")
    if ends:
        out(f"This sign-in ends on {ends[:10]} (Testing mode). Run this again then.")
    out("Posting from the page now goes straight to YouTube Shorts, public, on the owner's click.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
