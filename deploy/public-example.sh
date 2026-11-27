#!/bin/bash
# Clips Kitty Fire Kitty: choose the finished example everyone may open
# ("Open the finished example" on the page). docs/HOSTED-SETUP.md step 10.
#
#   sudo bash deploy/public-example.sh             lists the finished videos
#   sudo bash deploy/public-example.sh <video-id>  makes that one the example
#
# It writes CK_PUBLIC_VIDEO_IDS in /etc/clips-kitty-fire-kitty.public.env and
# restarts the engine. Nothing in it is secret. A public example is kept past
# the 24-hour clean-up.
set -euo pipefail

DATA=/var/lib/clips-kitty-fire-kitty
DB="$DATA/state.db"
PUBLIC_ENV=/etc/clips-kitty-fire-kitty.public.env

fail() {
	printf '\nNothing was changed: %s\n' "$*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] || fail "run it with sudo: sudo bash deploy/public-example.sh"
[ "$#" -le 1 ] || fail "give at most one video id"
[ -f "$DB" ] || fail "the engine has no finished videos yet; run the sample on the page first"

# Read-only: the engine may be running.
videos() {
	python3 - "$DB" <<'PY'
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
rows = db.execute(
    "SELECT v.video_id, COALESCE(v.title, ''), v.updated_at, COUNT(c.id) "
    "FROM videos v JOIN clips c ON c.video_id = v.video_id "
    "GROUP BY v.video_id ORDER BY v.updated_at DESC LIMIT 10"
).fetchall()
for vid, title, when, clips in rows:
    print(f"{vid}\t{clips} clips\t{when[:16]}\t{title[:60]}")
PY
}

if [ "$#" = 0 ]; then
	list="$(videos)"
	[ -n "$list" ] || fail "no video has clips yet; run the sample on the page first"
	echo "Finished videos, newest first (id, clips, when, title):"
	echo
	echo "$list"
	echo
	echo "Make one the example with: sudo bash deploy/public-example.sh <id>"
	exit 0
fi

id="$1"
[[ "$id" =~ ^[A-Za-z0-9_-]{1,64}$ ]] || fail "that does not look like a video id: $id"
videos | cut -f1 | grep -qx -- "$id" || fail "$id is not one of the finished videos (run it with no id to list them)"

umask 022
tmp="$(mktemp "$PUBLIC_ENV.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
printf '# The finished example everyone may open: video ids, comma separated.\nCK_PUBLIC_VIDEO_IDS=%s\n' "$id" >"$tmp"
chown root:root "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$PUBLIC_ENV"
trap - EXIT

systemctl restart clips-kitty-fire-kitty.service
echo "Saved. $id is now the finished example, and the engine was restarted."
