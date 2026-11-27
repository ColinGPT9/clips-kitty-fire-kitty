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
# It never prints a secret. The passphrase and the WoopSocial key are added
# afterwards by deploy/owner-setup.sh, which asks for them without echoing.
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

DATA=/var/lib/clips-kitty-fire-kitty
ENV_FILE=/etc/clips-kitty-fire-kitty.env
PUBLIC_ENV=/etc/clips-kitty-fire-kitty.public.env
UNIT=/etc/systemd/system/clips-kitty-fire-kitty.service
WRAPPER=/usr/local/sbin/clips-kitty-fire-kitty-render
SUDOERS=/etc/sudoers.d/clips-kitty-fire-kitty-render
HF_OPT=/opt/clips-kitty-fire-kitty/hyperframes
GROUP=clips-kitty-fire-kitty
RENDER_USER=ckrender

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

# ---- 1. system packages ------------------------------------------------------
say "Installing system packages (a few minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
# python + build tools, Caddy for HTTPS, OpenCV's libraries, a font for
# captions, and the libraries HyperFrames' headless Chrome needs.
apt-get install -y -q \
	python3 python3-venv python3-dev build-essential caddy curl ca-certificates git gnupg \
	xz-utils fonts-dejavu-core libgl1 libglib2.0-0t64 \
	libnss3 libatk1.0-0t64 libatk-bridge2.0-0t64 libgbm1 libasound2t64 libxkbcommon0 \
	libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libdrm2 libpango-1.0-0 libcairo2 libcups2t64

# ---- 2. FFmpeg 8.1, pinned by sha256 -----------------------------------------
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

# ---- 3. Node 22 for HyperFrames (NodeSource) ---------------------------------
if ! command -v node >/dev/null || ! node --version | grep -q '^v22\.'; then
	say "Installing Node 22"
	install -d -m 0755 /etc/apt/keyrings
	curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key |
		gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
	echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" \
		>/etc/apt/sources.list.d/nodesource.list
	apt-get update -q
	apt-get install -y -q nodejs
fi
node --version | grep -q '^v22\.' || fail "Node 22 did not install"

# ---- 4. the render user and the shared group ---------------------------------
say "Making the render user ($RENDER_USER)"
getent group "$GROUP" >/dev/null || groupadd --system "$GROUP"
id -u "$RENDER_USER" >/dev/null 2>&1 ||
	useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin \
		--gid "$GROUP" "$RENDER_USER"
usermod -aG "$GROUP" "$LOGIN_USER"

# ---- 5. the data folder ------------------------------------------------------
# 0710: the render group may pass through to tmp/ and animations/ but can't
# list the folder; everything else the engine writes is 0600/0700 (UMask).
install -d -o "$LOGIN_USER" -g "$GROUP" -m 0710 "$DATA"
install -d -o "$LOGIN_USER" -g "$GROUP" -m 2770 "$DATA/tmp" "$DATA/animations"
install -d -o "$LOGIN_USER" -g "$LOGIN_USER" -m 0700 "$DATA/samples"
install -o "$LOGIN_USER" -g "$LOGIN_USER" -m 0600 "$REPO/deploy/hosted-settings.yaml" "$DATA/settings.yaml"

# ---- 6. Python packages ------------------------------------------------------
say "Installing the Python packages (several minutes)"
[ -x "$REPO/.venv/bin/python" ] || as_user python3 -m venv "$REPO/.venv"
# CPU PyTorch first, as the Dockerfile does, so nothing pulls CUDA wheels.
as_user "$REPO/.venv/bin/pip" install -q --index-url https://download.pytorch.org/whl/cpu torch torchvision
as_user "$REPO/.venv/bin/pip" install -q -r "$REPO/requirements.txt"
as_user "$REPO/.venv/bin/python" -c "import jwt" || fail "PyJWT is missing from requirements.txt"

# ---- 7. the perception models (no Ollama) ------------------------------------
say "Fetching the models (Whisper, TalkNet, PANNs, the voice models, YOLOv8)"
(
	cd "$REPO"
	as_user .venv/bin/python scripts/fetch_whisper.py
	as_user .venv/bin/python scripts/fetch_asd_model.py
	as_user .venv/bin/python scripts/fetch_panns.py
	as_user .venv/bin/python scripts/fetch_voice_model.py
	# Ultralytics saves a bare weights name next to the working folder, the
	# repo root, where core/binaries.py yolo_weights() looks.
	as_user .venv/bin/python -c "from ultralytics import YOLO; YOLO('yolov8n-pose.pt'); YOLO('yolov8n.pt')"
	# RapidOCR's models ship inside its wheel (requirements.txt).
)

# ---- 8. HyperFrames (pinned in video/hyperframes.py) -------------------------
say "Installing HyperFrames and its headless Chrome"
(cd "$REPO" && as_user .venv/bin/python scripts/fetch_hyperframes.py)
# A root-owned, read-only copy outside /home, which the render sandbox hides.
mkdir -p /opt/clips-kitty-fire-kitty
rm -rf "$HF_OPT.new"
cp -a "$REPO/vendor/hyperframes" "$HF_OPT.new"
chown -R root:root "$HF_OPT.new"
chmod -R a+rX,go-w "$HF_OPT.new"
rm -rf "$HF_OPT.old"
[ ! -e "$HF_OPT" ] || mv "$HF_OPT" "$HF_OPT.old"
mv "$HF_OPT.new" "$HF_OPT"
rm -rf "$HF_OPT.old"
chrome="$(find "$HF_OPT/cache" -type f -name chrome-headless-shell 2>/dev/null | head -n 1 || true)"
if [ -n "$chrome" ]; then
	missing="$(ldd "$chrome" | grep 'not found' || true)"
	[ -z "$missing" ] || printf 'Warning: headless Chrome is missing libraries:\n%s\n' "$missing" >&2
else
	echo "Warning: HyperFrames' headless Chrome was not found under $HF_OPT/cache" >&2
fi

# ---- 9. the render wrapper and its one sudo permission -----------------------
say "Allowing the engine to start HyperFrames as $RENDER_USER"
install -o root -g root -m 0755 "$REPO/deploy/clips-kitty-fire-kitty-render.sh" "$WRAPPER"
tmp_sudoers="$(mktemp)"
printf '# Clips Kitty Fire Kitty: the engine may run the HyperFrames wrapper as root, which\n# runs it as %s in a sandbox. Nothing else.\n%s ALL=(root) NOPASSWD: %s\n' \
	"$RENDER_USER" "$LOGIN_USER" "$WRAPPER" >"$tmp_sudoers"
visudo -cf "$tmp_sudoers" >/dev/null || fail "the sudoers line did not validate"
install -o root -g root -m 0440 "$tmp_sudoers" "$SUDOERS"
rm -f "$tmp_sudoers"

# ---- 10. the env files (made once, never printed) ----------------------------
if [ ! -f "$ENV_FILE" ]; then
	(umask 077 && printf 'CK_INTERNAL_NOTE=\n' >"$ENV_FILE")
fi
chown root:root "$ENV_FILE"
chmod 0600 "$ENV_FILE"
[ -f "$PUBLIC_ENV" ] || printf '# The finished example everyone may open: video ids, comma separated.\nCK_PUBLIC_VIDEO_IDS=\n' >"$PUBLIC_ENV"
chmod 0644 "$PUBLIC_ENV"

# ---- 11. the engine's service ------------------------------------------------
say "Starting the engine"
ref="$(as_user git -C "$REPO" describe --tags --exact-match 2>/dev/null || as_user git -C "$REPO" rev-parse HEAD)"
SOURCE_URL="https://github.com/ColinGPT9/clips-kitty-fire-kitty/tree/$ref"
sed -e "s|@USER@|$LOGIN_USER|g" -e "s|@REPO@|$REPO|g" -e "s|@DOMAIN@|$DOMAIN|g" \
	-e "s|@PROJECT_ID@|$PROJECT_ID|g" -e "s|@PROJECT_NUMBER@|$PROJECT_NUMBER|g" \
	-e "s|@APP_ID@|$APP_ID|g" -e "s|@SOURCE_URL@|$SOURCE_URL|g" \
	"$REPO/deploy/clips-kitty-fire-kitty.service.template" >"$UNIT"
chmod 0644 "$UNIT"
systemctl daemon-reload
systemctl enable clips-kitty-fire-kitty.service >/dev/null
systemctl restart clips-kitty-fire-kitty.service

# ---- 12. HTTPS (Caddy) -------------------------------------------------------
say "Setting up HTTPS for $DOMAIN"
[ -f /etc/caddy/Caddyfile.before-clips-kitty-fire-kitty ] || cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-clips-kitty-fire-kitty 2>/dev/null || true
sed -e "s|@DOMAIN@|$DOMAIN|g" "$REPO/deploy/Caddyfile.template" >/etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null || fail "the Caddyfile did not validate"
systemctl enable caddy >/dev/null
systemctl restart caddy

# ---- 13. wait for the engine, then for HTTPS ---------------------------------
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

# ---- 14. a quick check that the sandbox starts -------------------------------
scratch="$(as_user mktemp -d -p "$DATA/tmp" setup-check-XXXXXX)"
if as_user sudo -n "$WRAPPER" "$scratch" -- --version >/dev/null 2>&1; then
	echo "HyperFrames starts as $RENDER_USER: OK"
else
	echo "Warning: HyperFrames did not start as $RENDER_USER. Try: sudo -u $LOGIN_USER sudo -n $WRAPPER $scratch -- --version" >&2
fi
rm -rf "$scratch"

cat <<DONE

Clips Kitty Fire Kitty's engine is set up.

  Engine:  https://$DOMAIN
  Page:    https://$PROJECT_ID.web.app (after the page is deployed)
  Source:  $SOURCE_URL

Next, in this same window:
  sudo bash deploy/owner-setup.sh

For the agent: the engine host for firebase.json is $DOMAIN.
DONE
