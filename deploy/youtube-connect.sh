#!/bin/bash
# Clips Kitty Fire Kitty: connect the owner's YouTube channel, so the owner's
# click on the page posts straight to YouTube Shorts with YouTube's own API
# (YouTube Data API v3). docs/HOSTED-SETUP.md, "Connect YouTube".
#
#   sudo bash deploy/youtube-connect.sh
#   sudo bash deploy/youtube-connect.sh --production   (consent screen In production)
#
# It runs hosted/youtube_connect.py as the engine's own user (ckengine), so
# the saved sign-in is the engine's alone: a 0600 file under
# /var/lib/clips-kitty-fire-kitty/credentials. The client ID and secret are
# typed with nothing shown, nothing printed and nothing logged. Google's
# device sign-in shows an address and a code: open the address on your PC,
# type the code, pick the channel and press Allow. Run it again to sign in
# again (a consent screen in Testing mode ends a sign-in after 7 days).
set -euo pipefail
set +x

ENGINE_USER=ckengine
ENGINE_HOME=/var/lib/ckengine
DATA=/var/lib/clips-kitty-fire-kitty
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

fail() {
	printf '\nNothing was saved: %s\n' "$*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] || fail "run it with sudo: sudo bash deploy/youtube-connect.sh"
id "$ENGINE_USER" >/dev/null 2>&1 || fail "run deploy/setup-lightsail.sh first"
[ -d "$DATA" ] || fail "run deploy/setup-lightsail.sh first"
[ -x "$REPO/.venv/bin/python" ] || fail "run deploy/setup-lightsail.sh first"
case "${1:-}" in
"" | --production) ;;
*) fail "the only option is --production" ;;
esac

cd "$REPO"
exec sudo -u "$ENGINE_USER" env -i PATH=/usr/bin:/bin HOME="$ENGINE_HOME" LANG=C.UTF-8 \
	PYTHONUTF8=1 CLIPS_STUDIO_DATA_DIR="$DATA" \
	"$REPO/.venv/bin/python" -m hosted.youtube_connect "$@"
