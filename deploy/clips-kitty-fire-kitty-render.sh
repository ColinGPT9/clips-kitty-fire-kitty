#!/bin/bash
# Clips Kitty Fire Kitty: run one HyperFrames command as the ckrender user, in a sandbox.
#
# deploy/setup-lightsail.sh installs this as /usr/local/sbin/clips-kitty-fire-kitty-render
# (root, 0755) and lets the engine's user run exactly this one file with sudo,
# with no password (/etc/sudoers.d/clips-kitty-fire-kitty-render). Nothing else is allowed.
#
# Called by the engine (video/hyperframes.py, hosted mode only) as:
#   sudo -n /usr/local/sbin/clips-kitty-fire-kitty-render <project dir> -- <hyperframes args...>
#
# The engine never chooses the program: this always runs Node with the
# HyperFrames CLI installed under /opt/clips-kitty-fire-kitty/hyperframes. What a render
# can touch:
#   - write: its own scratch folder (under /var/lib/clips-kitty-fire-kitty/tmp) and the one
#     output folder named by -o (under /var/lib/clips-kitty-fire-kitty/animations), and
#     HyperFrames' own history and font cache (/var/cache/clips-kitty-fire-kitty-render);
#   - read: the rest of the system, read-only, minus /home, the engine's
#     secrets and every visitor's uploads. The data folder itself is 0710, so
#     ckrender cannot list it or open the engine's files (all 0600/0700).
# A written animation is untrusted HTML, so this matters (design section 6).
set -euo pipefail
umask 077

DATA=/var/lib/clips-kitty-fire-kitty
SCRATCH="$DATA/tmp"
ANIM="$DATA/animations"
HF=/opt/clips-kitty-fire-kitty/hyperframes
NODE=/usr/bin/node
CLI="$HF/node_modules/hyperframes/bin/hyperframes.mjs"
GROUP=clips-kitty-fire-kitty
RENDER_USER=ckrender
STATE=/var/cache/clips-kitty-fire-kitty-render

die() {
	echo "clips-kitty-fire-kitty-render: $*" >&2
	exit 64
}

[ "$#" -ge 2 ] || die "usage: clips-kitty-fire-kitty-render <project dir> -- <hyperframes args...>"
[ "$2" = "--" ] || die "usage: clips-kitty-fire-kitty-render <project dir> -- <hyperframes args...>"
[ -x "$NODE" ] || die "Node is missing at $NODE"
[ -f "$CLI" ] || die "HyperFrames is missing at $CLI"
[ -d "$STATE" ] || die "$STATE is missing; run deploy/setup-lightsail.sh again"

project=$(realpath -e -- "$1") || die "no such project folder"
[ -d "$project" ] || die "the project is not a folder"
case "$project/" in
"$SCRATCH"/?*/) ;;
*) die "the project folder must be under $SCRATCH" ;;
esac
# The writable folder is the top-level scratch folder the project sits in
# (the engine's mkdtemp folder), so a render can't write to its neighbours.
rel="${project#"$SCRATCH"/}"
top="$SCRATCH/${rel%%/*}"
[ -d "$top" ] && [ ! -L "$top" ] || die "bad scratch folder"
shift 2
args=("$@")

# The output folder of a render (-o <file>), if any: only under the
# animations folder or inside the scratch folder.
writable=("$top")
want_out=0
for a in "${args[@]}"; do
	out=""
	if [ "$want_out" = 1 ]; then
		out="$a"
		want_out=0
	elif [ "$a" = "-o" ] || [ "$a" = "--output" ]; then
		want_out=1
		continue
	elif [ "${a#--output=}" != "$a" ]; then
		out="${a#--output=}"
	fi
	[ -n "$out" ] || continue
	case "$out" in
	/*) ;;
	*) out="$project/$out" ;;
	esac
	parent=$(realpath -e -- "$(dirname -- "$out")") || die "the output folder does not exist"
	case "$parent/" in
	"$ANIM"/*)
		[ "$parent" = "$ANIM" ] || [ ! -L "$parent" ] || die "bad output folder"
		chgrp "$GROUP" "$parent"
		chmod 2770 "$parent"
		writable+=("$parent")
		;;
	"$top"/*) ;;
	*) die "the output must be under $ANIM or the project's scratch folder" ;;
	esac
done
[ "$want_out" = 0 ] || die "-o needs a file name"

# The engine made the scratch folder 0700; share it with the render group.
chgrp -R "$GROUP" -- "$top"
chmod -R g+rwX -- "$top"
find "$top" -type d -exec chmod g+s {} +

# FFmpeg and the cache are fixed paths here, the same values the engine's
# video/hyperframes.py env() would give (the caller's environment is not used).
# The cache under /opt (their pinned Chrome) is root's and read-only, so
# HyperFrames' own writes go elsewhere: its history and compressed fonts to
# $STATE (the render user's alone), and no render slot lock (the engine runs
# one render at a time; the lock folder would be root's and refused).
# ProtectSystem=strict, not ReadOnlyPaths=/, so /dev/shm stays writable for
# Chrome.
exec systemd-run --quiet --wait --pipe --collect --service-type=exec \
	--uid="$RENDER_USER" --gid="$GROUP" \
	--working-directory="$project" \
	-p UMask=0007 \
	-p ProtectHome=yes \
	-p ProtectSystem=strict \
	-p "ReadWritePaths=${writable[*]} $STATE" \
	-p "InaccessiblePaths=-$DATA/secrets -$DATA/hosted -/etc/clips-kitty-fire-kitty.env" \
	-p PrivateTmp=yes \
	-p NoNewPrivileges=yes \
	-p RuntimeMaxSec=120 \
	-p MemoryMax=4G \
	-p TasksMax=512 \
	-p Nice=10 \
	--setenv=HOME=/tmp \
	--setenv=PATH=/usr/local/bin:/usr/bin:/bin \
	--setenv=HYPERFRAMES_AGENT=1 \
	--setenv=HYPERFRAMES_NO_TELEMETRY=1 \
	--setenv=DO_NOT_TRACK=1 \
	--setenv=HYPERFRAMES_NO_UPDATE_CHECK=1 \
	--setenv=HYPERFRAMES_SKIP_SKILLS=1 \
	--setenv=HYPERFRAMES_NO_OPTIONAL_INSTALL=1 \
	--setenv=HYPERFRAMES_FFMPEG_PATH=/opt/ffmpeg/bin/ffmpeg \
	--setenv=HYPERFRAMES_FFPROBE_PATH=/opt/ffmpeg/bin/ffprobe \
	--setenv="HYPERFRAMES_CACHE_DIR=$HF/cache" \
	--setenv=HYPERFRAMES_RENDER_LOCK=off \
	--setenv="HYPERFRAMES_HISTORY_ROOT=$STATE/history" \
	--setenv="HYPERFRAMES_FONT_CACHE_DIR=$STATE/fonts" \
	--setenv=PRODUCER_RESTRICT_PAGE_NETWORK=true \
	-- "$NODE" "$CLI" "${args[@]}"
