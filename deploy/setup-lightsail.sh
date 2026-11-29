#!/bin/bash
# Clips Kitty Fire Kitty: set up (or update) the hosted engine on a fresh Lightsail
# Ubuntu 24.04 server. docs/HOSTED-SETUP.md step 6.
#
#   sudo bash deploy/setup-lightsail.sh <domain> <project-id> <project-number> <app-id>
#
#   <domain>          the server's name, e.g. 3-91-20-7.sslip.io (no DNS needed)
#   <project-id>      the Firebase project ID, e.g. clips-kitty-fire-kitty
#   <project-number>  the Firebase project number (public, not a secret)
#   <app-id>          the Firebase web App ID, e.g. 1:123456789012:web:abc123
#
# Running it again updates the server in place: it pulls the repo first.
# It never prints a secret. The passphrase is added afterwards by
# deploy/owner-setup.sh, and the YouTube sign-in by deploy/youtube-connect.sh,
# which ask for them without echoing.
set -euo pipefail

say() { printf '\n== %s\n' "$*"; }
fail() {
	printf '\nSetup stopped: %s\n' "$*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] || fail "run it with sudo: sudo bash deploy/setup-lightsail.sh <domain> <project-id> <project-number> <app-id>"
[ "$#" = 4 ] || fail "it needs four values: <domain> <project-id> <project-number> <app-id>"

DOMAIN="$1"
PROJECT_ID="$2"
PROJECT_NUMBER="$3"
APP_ID="$4"
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] || fail "the domain looks wrong: $DOMAIN"
[[ "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || fail "the project ID looks wrong: $PROJECT_ID"
[[ "$PROJECT_NUMBER" =~ ^[0-9]{6,20}$ ]] || fail "the project number should be digits only"
[[ "$APP_ID" =~ ^1:[0-9]+:web:[0-9a-f]+$ ]] || fail "the App ID should look like 1:123456789012:web:abc123"

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOGIN_USER="${SUDO_USER:-}"
[ -n "$LOGIN_USER" ] && [ "$LOGIN_USER" != root ] ||
	fail "run it with sudo from your normal login (ubuntu), not as root"
as_user() { sudo -u "$LOGIN_USER" -H "$@"; }

# The engine runs as its own system user, never as the login user: on
# Lightsail's Ubuntu image the login user may sudo anything with no password
# (cloud-init), so an engine running as it would be root in all but name.
# ckengine has no login, no shell and no sudo permission.
# It reads the repo and its venv but can't change them.
ENGINE_USER=ckengine
ENGINE_HOME=/var/lib/ckengine
DATA=/var/lib/clips-kitty-fire-kitty
ENV_FILE=/etc/clips-kitty-fire-kitty.env
PUBLIC_ENV=/etc/clips-kitty-fire-kitty.public.env
UNIT=/etc/systemd/system/clips-kitty-fire-kitty.service
# A fresh server is often still installing updates for its first minutes:
# wait for the package lock instead of stopping.
APT_WAIT=(-o DPkg::Lock::Timeout=600)

# FFmpeg 8.1, the same release line the desktop app is tested on
# (scripts/fetch_ffmpeg.py pins 8.1.2). A dated BtbN build, never a
# "-latest-" asset (those are replaced every day). The sha256 is the one in
# that release's published checksums.sha256. Month-end builds are kept.
FFMPEG_TAG=autobuild-2026-08-31-13-27
FFMPEG_NAME=ffmpeg-n8.1.2-50-g1a748fe2cd-linux64-gpl-8.1
FFMPEG_SHA256=c733b4b2951e5957e15505f788b2c65a7a41b6da4b289e295852cc38079b4d2b
FFMPEG_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/$FFMPEG_TAG/$FFMPEG_NAME.tar.xz"

# ---- 0. the newest code ------------------------------------------------------
if [ "${FK_SETUP_PULLED:-}" != 1 ] && [ -d "$REPO/.git" ]; then
	say "Getting the newest code"
	before="$(as_user git -C "$REPO" rev-parse HEAD)"
	as_user git -C "$REPO" pull --ff-only || fail "git pull failed; nothing was changed"
	after="$(as_user git -C "$REPO" rev-parse HEAD)"
	if [ "$before" != "$after" ]; then
		export FK_SETUP_PULLED=1
		exec bash "$REPO/deploy/setup-lightsail.sh" "$@"
	fi
fi
[ -f "$REPO/deploy/hosted-settings.yaml" ] || fail "deploy/hosted-settings.yaml is missing from the repo"
[ -f "$REPO/deploy/requirements-hosted.txt" ] || fail "deploy/requirements-hosted.txt is missing from the repo"

# ---- 1. a 2 GB swap file -----------------------------------------------------
# The 4 GB plan with no models should almost never touch it. It is insurance
# against a pip peak or an odd source file. Swappiness 10 keeps it that way.
# Safe to run again: each part checks first.
say "Adding a 2 GB swap file"
if [ ! -f /swapfile ]; then
	fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
	chmod 600 /swapfile
	mkswap /swapfile >/dev/null
fi
swapon --show=NAME --noheadings | grep -qx /swapfile || swapon /swapfile
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
printf 'vm.swappiness=10\n' >/etc/sysctl.d/99-clips-kitty.conf
sysctl -q -w vm.swappiness=10

# ---- 2. system packages ------------------------------------------------------
say "Installing system packages (a few minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get "${APT_WAIT[@]}" update -q
# python + build tools, Caddy for HTTPS, OpenCV's libraries, a font for
# captions, acl (to let the engine's user into the repo folder only), and the
# VA-API libraries: the engine decodes with -hwaccel auto, and this FFmpeg
# build aborts when libva-drm.so.2 is missing instead of falling back to
# software decoding on a server with no GPU.
apt-get "${APT_WAIT[@]}" install -y -q \
	python3 python3-venv python3-dev build-essential caddy curl ca-certificates git acl \
	xz-utils fonts-dejavu-core libgl1 libglib2.0-0t64 libva2 libva-drm2

# ---- 3. FFmpeg 8.1, pinned by sha256 -----------------------------------------
if [ ! -x "/opt/$FFMPEG_NAME/bin/ffmpeg" ]; then
	say "Installing FFmpeg ($FFMPEG_NAME)"
	tmp="$(mktemp -d)"
	curl -fL --retry 3 -o "$tmp/ffmpeg.tar.xz" "$FFMPEG_URL"
	echo "$FFMPEG_SHA256  $tmp/ffmpeg.tar.xz" | sha256sum -c - || fail "the FFmpeg download does not match its published checksum"
	mkdir -p "/opt/$FFMPEG_NAME"
	tar -xJf "$tmp/ffmpeg.tar.xz" -C "/opt/$FFMPEG_NAME" --strip-components=1
	rm -rf "$tmp"
fi
ln -sfn "/opt/$FFMPEG_NAME" /opt/ffmpeg
ffmpeg_version="$(/opt/ffmpeg/bin/ffmpeg -hide_banner -version)"
[[ "$ffmpeg_version" == "ffmpeg version n8.1"* ]] || fail "FFmpeg in /opt/ffmpeg is not 8.1"

# ---- 4. the engine user ------------------------------------------------------
say "Making the engine user ($ENGINE_USER)"
id -u "$ENGINE_USER" >/dev/null 2>&1 ||
	useradd --system --user-group --no-create-home --home-dir "$ENGINE_HOME" \
		--shell /usr/sbin/nologin "$ENGINE_USER"
# Its home holds only small caches, never a model (step 7 checks).
install -d -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0700 "$ENGINE_HOME"

# ---- 5. the data folder ------------------------------------------------------
# The engine's alone: everything it writes is 0600/0700 (UMask).
if [ -d "$DATA" ]; then
	# Files an older version left owned by the login user become the engine's.
	chown -R --from="$LOGIN_USER" "$ENGINE_USER" "$DATA"
	chown -R --from=":$LOGIN_USER" ":$ENGINE_USER" "$DATA"
fi
install -d -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0700 "$DATA" "$DATA/tmp" "$DATA/samples"
install -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0600 "$REPO/deploy/hosted-settings.yaml" "$DATA/settings.yaml"

# ---- 6. Python packages ------------------------------------------------------
say "Installing the Python packages (a few minutes)"
[ -x "$REPO/.venv/bin/python" ] || as_user python3 -m venv "$REPO/.venv"
# The server's own list: no AI model and no package that carries one. Every
# AI step runs in Gemini through Firebase AI Logic, in the visitor's tab.
as_user "$REPO/.venv/bin/pip" install -q -r "$REPO/deploy/requirements-hosted.txt"
as_user "$REPO/.venv/bin/python" -c "import jwt" || fail "PyJWT is missing from deploy/requirements-hosted.txt"

# ---- 7. no AI model on this server -------------------------------------------
say "Making sure no AI model is on this server"
# A server set up by an older version of this script has model files and
# model packages: remove them. On a new server there is nothing to remove.
rm -rf "$REPO/models" "$REPO/vendor/whisper" "$REPO"/yolov8n*.pt \
	"$ENGINE_HOME/.cache/huggingface" "$ENGINE_HOME/.cache/torch" "$DATA/voices"
as_user "$REPO/.venv/bin/pip" uninstall -y -q \
	torch torchvision faster-whisper ctranslate2 nvidia-cublas-cu12 ultralytics ultralytics-thop \
	rapidocr-onnxruntime onnxruntime piper-tts python_speech_features nvidia-ml-py 2>/dev/null || true
# OpenCV's wheel carries Haar cascade face models. The engine does not use
# them in hosted mode; delete them so the server holds none.
rm -f "$REPO"/.venv/lib/python3*/site-packages/cv2/data/haarcascade_*.xml
# The check: any model file left stops the setup. A .pth or .model file under
# 64 KB is not a model (Python's own path files end in .pth).
models="$(find "$REPO" "$ENGINE_HOME" "$DATA" \( -name '*.onnx' -o -name '*.pt' -o -name '*.safetensors' \
	-o -name 'haarcascade_*.xml' -o -name 'model.bin' -o -name '*.tflite' -o -name '*.gguf' \
	-o \( -name '*.pth' -size +64k \) -o \( -name '*.model' -size +64k \) \) -print 2>/dev/null || true)"
[ -z "$models" ] || fail "model files are still on the server: $models"
echo "No AI model is installed on this server."

# ---- 8. the engine may read the code, not change it --------------------------
say "Letting $ENGINE_USER read the code"
# Read for everyone, write for nobody but the login user. The repo and its
# venv are the login user's; the engine runs from them as $ENGINE_USER.
chmod -R o+rX,o-w "$REPO"
# Pass through each folder above the repo (the login user's home is 0750),
# without being able to list it: an ACL for this one user, nothing wider.
dir="$REPO"
while [ "$dir" != / ]; do
	dir="$(dirname "$dir")"
	sudo -u "$ENGINE_USER" test -x "$dir" || setfacl -m "u:$ENGINE_USER:--x" "$dir"
done
sudo -u "$ENGINE_USER" test -r "$REPO/main.py" ||
	fail "$ENGINE_USER can't read $REPO/main.py"
sudo -u "$ENGINE_USER" test -x "$REPO/.venv/bin/python" ||
	fail "$ENGINE_USER can't run $REPO/.venv/bin/python"
! sudo -u "$ENGINE_USER" test -w "$REPO/main.py" ||
	fail "$ENGINE_USER can change $REPO/main.py; it should only read it"

# ---- 9. the env files (made once, never printed) -----------------------------
if [ ! -f "$ENV_FILE" ]; then
	(umask 077 && printf 'CK_INTERNAL_NOTE=\n' >"$ENV_FILE")
fi
chown root:root "$ENV_FILE"
chmod 0600 "$ENV_FILE"
[ -f "$PUBLIC_ENV" ] || printf '# The finished example everyone may open: video ids, comma separated.\nCK_PUBLIC_VIDEO_IDS=\n' >"$PUBLIC_ENV"
chmod 0644 "$PUBLIC_ENV"

# ---- 10. the engine's service -------------------------------------------------
say "Starting the engine"
# The engine must start with only the server's packages: try its imports
# first, as its own user, so a missing package stops here with a clear line.
(cd "$REPO" && sudo -u "$ENGINE_USER" env HOME="$ENGINE_HOME" CLIPS_KITTY_HOSTED=1 \
	CLIPS_STUDIO_DATA_DIR="$DATA" TMPDIR="$DATA/tmp" \
	.venv/bin/python -c "import main; from server.api import create_app") ||
	fail "the engine can't start with deploy/requirements-hosted.txt (see the error above)"
ref="$(as_user git -C "$REPO" describe --tags --exact-match 2>/dev/null || as_user git -C "$REPO" rev-parse HEAD)"
SOURCE_URL="https://github.com/ColinGPT9/clips-kitty-fire-kitty/tree/$ref"
sed -e "s|@USER@|$ENGINE_USER|g" -e "s|@HOME@|$ENGINE_HOME|g" -e "s|@REPO@|$REPO|g" -e "s|@DOMAIN@|$DOMAIN|g" \
	-e "s|@PROJECT_ID@|$PROJECT_ID|g" -e "s|@PROJECT_NUMBER@|$PROJECT_NUMBER|g" \
	-e "s|@APP_ID@|$APP_ID|g" -e "s|@SOURCE_URL@|$SOURCE_URL|g" \
	"$REPO/deploy/clips-kitty-fire-kitty.service.template" >"$UNIT"
chmod 0644 "$UNIT"
systemctl daemon-reload
systemctl enable clips-kitty-fire-kitty.service >/dev/null
systemctl restart clips-kitty-fire-kitty.service

# ---- 11. HTTPS (Caddy) -------------------------------------------------------
say "Setting up HTTPS for $DOMAIN"
[ -f /etc/caddy/Caddyfile.before-clips-kitty-fire-kitty ] || cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-clips-kitty-fire-kitty 2>/dev/null || true
sed -e "s|@DOMAIN@|$DOMAIN|g" "$REPO/deploy/Caddyfile.template" >/etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null || fail "the Caddyfile did not validate"
systemctl enable caddy >/dev/null
systemctl restart caddy

# ---- 12. wait for the engine, then for HTTPS ---------------------------------
say "Waiting for the engine"
# Any HTTP answer means it is up (in hosted mode it asks for App Check).
up=0
for _ in $(seq 1 90); do
	code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:8765/health || true)"
	if [ -n "$code" ] && [ "$code" != 000 ]; then
		up=1
		break
	fi
	sleep 2
done
[ "$up" = 1 ] || fail "the engine did not start. See: sudo journalctl -u clips-kitty-fire-kitty -n 80"

say "Checking HTTPS (the certificate can take a minute)"
https=0
for _ in $(seq 1 40); do
	code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "https://$DOMAIN/health" || true)"
	if [ "$code" = 404 ]; then
		https=1
		break
	fi
	sleep 3
done
[ "$https" = 1 ] || fail "HTTPS is not answering yet. Is port 443 open in the Lightsail firewall (IPv4 and IPv6)? See: sudo journalctl -u caddy -n 80"

cat <<DONE

Clips Kitty Fire Kitty's engine is set up.

  Engine:  https://$DOMAIN
  Page:    https://$PROJECT_ID.web.app (after the page is deployed)
  Source:  $SOURCE_URL

Next, in this same window:
  sudo bash deploy/owner-setup.sh
  sudo bash deploy/youtube-connect.sh

For the agent: the engine host for firebase.json is $DOMAIN.
DONE
