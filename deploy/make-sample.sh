#!/bin/bash
# Clips Kitty Fire Kitty: make an uploaded video the page's sample, the video
# behind "Try a sample gameplay recording" (and AI Chat's sample:gta6).
# docs/HOSTED-SETUP.md step 10.
#
#   sudo bash deploy/make-sample.sh <video-id> "<credit text>" "<credit link>"
#
# First upload the sample file on the page in owner mode and let its run
# finish: that run's speech is transcribed by Gemini through Firebase AI Logic
# in the browser (the transcript's source starts with browser/), so a
# visitor's sample run skips speech-to-text. This refuses any other
# transcript, so one made by a local model can never become the sample's.
# It copies that video and its transcript into the samples folder and writes
# samples.json with the sample's saved layout (facecam on top, gameplay
# below, checked on this video's frames). samples.json names the CC BY creator
# for the page's credit line, so it lives only on the server, never in the
# repo. The engine reads it on every request: no restart, runs keep going.
set -euo pipefail

DATA=/var/lib/clips-kitty-fire-kitty
DB="$DATA/state.db"
ENGINE_USER=ckengine
NAME=gta6
TITLE="Sample gameplay recording (GTA 6)"

fail() {
	printf '\nNothing was changed: %s\n' "$*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] || fail 'run it with sudo: sudo bash deploy/make-sample.sh <video-id> "<credit text>" "<credit link>"'
[ "$#" = 3 ] || fail 'give three values: the video id, the credit text and the credit link, each in quotes'
id="$1"
credit_text="$2"
credit_url="$3"
[[ "$id" =~ ^[A-Za-z0-9_-]{1,64}$ ]] || fail "that does not look like a video id: $id"
[ -n "$credit_text" ] || fail "the credit text is empty"
[[ "$credit_url" =~ ^https://[^[:space:]]+$ ]] || fail "the credit link must start with https://"
[ -d "$DATA/samples" ] || fail "the samples folder is missing; run deploy/setup-lightsail.sh first"
[ -f "$DB" ] || fail "the engine has no videos yet; upload the sample on the page first"
video="$DATA/downloads/$id.mp4"
transcript="$DATA/transcripts/$id.json"
[ -f "$video" ] || fail "there is no uploaded video $id (sudo bash deploy/public-example.sh lists the finished ones)"
[ -f "$transcript" ] || fail "$id has no transcript yet; let its run on the page finish first"

# Only a transcript Gemini made in the browser (source "browser/...").
python3 - "$transcript" <<'CHECK' || fail "$id's transcript was not made by Gemini in the browser; run it again on the page"
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        source = json.load(fh).get("source")
except (OSError, ValueError, AttributeError):
    sys.exit("the transcript can't be read")
if not (isinstance(source, str) and source.startswith("browser/")):
    sys.exit("the transcript's source is not browser/")
CHECK

umask 077
tmp="$(mktemp "$DATA/samples.json.XXXXXX")"
trap 'rm -f "$tmp"' EXIT

# Read-only on the database (the engine may be running). json.dump quotes the
# credit text safely, whatever it holds.
python3 - "$DB" "$id" "$tmp" "$NAME" "$TITLE" "$credit_text" "$credit_url" <<'PY' || fail "could not read $id from the engine's list of videos"
import json, sqlite3, sys
db, vid, out, name, title, credit_text, credit_url = sys.argv[1:8]
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
cols = {r[1] for r in con.execute("PRAGMA table_info(videos)")}
length = "COALESCE(duration, 0)" if "duration" in cols else "0"
row = con.execute(f"SELECT {length} FROM videos WHERE video_id = ?", (vid,)).fetchone()
if row is None:
    sys.exit(f"{vid} is not in the engine's list of videos")
entry = {
    "name": name,
    "title": title,
    "file": f"samples/{name}.mp4",
    "transcript": f"samples/{name}.transcript.json",
    "seconds": round(float(row[0] or 0), 1),
    "credit_text": credit_text,
    "credit_url": credit_url,
    "licence": "CC BY",
    # This video's saved layout, checked on its frames: a sample run needs no
    # boxes placed and no model looks for the webcam.
    "layout": "gaming",
    "gaming_layout": {
        "preset": "split", "order": "cam_top", "divider": 0.45, "game_fit": "fill",
        "game_align": "center", "safe": "all", "cam": [0.012, 0.66, 0.17, 0.34],
        "panels": [], "by": "user",
    },
}
with open(out, "w", encoding="utf-8") as fh:
    json.dump({"samples": [entry]}, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
print(f"{name}: {entry['seconds']} s")
PY

install -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0600 "$video" "$DATA/samples/$NAME.mp4"
install -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0600 "$transcript" "$DATA/samples/$NAME.transcript.json"
chown "$ENGINE_USER:$ENGINE_USER" "$tmp"
chmod 0600 "$tmp"
mv -f "$tmp" "$DATA/samples.json"
trap - EXIT
echo "Saved. \"Try a sample gameplay recording\" now runs $id's video, credited as: $credit_text"
