"""Where a hosted run's video comes from: an upload or a sample (section 4).

    PUT  /hosted/upload?name=<file name>   the file as the raw body
    POST /hosted/run {source, options}     source "sample:<name>" | "upload:<video_id>"

No downloads from YouTube or anywhere else: POST /jobs with a link is refused
by the guard, and a loopback POST /jobs from the MCP tool queue_video with a
sample: or upload: url is rerouted here.

The job payload is built from an allow-list, never copied from the request:
`focus` (at most 300 characters), `clip_length` ("short" or "long"),
`layout` (only "gaming": the web version makes gaming Shorts only) and
`gaming_layout` (the boxes the person placed in the page's layout picker,
cleaned by core.modes.clean_gaming, always `by: "user"`, so no model ever
looks for the webcam). With no boxes, a sample gets its saved layout and an
upload the whole game over a blurred background with no webcam. It adds
`visitor` (the Worker runs the job with it as hosted.context.VISITOR), and
`owner: true` only with a valid X-CK-Owner. So `then` (post when done),
`folder`, `branding_id`, `sports`, `remote` and every other key never reach a
visitor's job. In hosted mode the Worker also ignores `then` unless the
payload says `owner: true` (server/jobs.py), which covers a retry too.

Samples: <data>/samples.json on the server (deploy/samples.example.json shows
the shape; the real one names the CC BY creator for the on-screen credit and
lives only on the server). A sample run hard-links the sample file to a new
per-visitor video id and copies its transcript, so it is not transcribed again.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from core.paths import discard
from hosted import RUNTIME, limits, owner, visitors

router = APIRouter()

FOCUS_MAX = 300
CLIP_LENGTHS = {"short": False, "long": True}
LAYOUTS = ("gaming",)
GAMING_ONLY = "The web version makes gaming Shorts only."
# An upload with no boxes placed (Chrome could not decode it for the picker,
# or AI Chat queued it): the whole game over a blurred background, no webcam.
BLURRED_DEFAULT = {"preset": "blurred", "cam": None, "by": "user", "panels": []}
UPLOAD_SUFFIXES = (".mp4", ".mov", ".webm", ".mkv")
SAMPLE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")

BUSY = ("The demo is busy. Open the finished example while you wait, "
        "or try again in a few minutes.")
NO_DOWNLOADS = "The web demo can't download videos. Upload a file or use the sample."


class RunIn(BaseModel):
    source: str = ""
    options: dict | None = None


# ---- samples ------------------------------------------------------------------


def samples_file() -> Path:
    override = os.environ.get("CK_SAMPLES_FILE", "").strip()
    return Path(override) if override else Path(RUNTIME.data_dir) / "samples.json"


def load_samples() -> list[dict]:
    try:
        raw = json.loads(samples_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("samples") if isinstance(raw, dict) else raw
    return [s for s in items or [] if isinstance(s, dict) and SAMPLE_NAME_RE.match(str(s.get("name") or ""))]


def public_samples() -> list[dict]:
    """What the page may show: never a file path."""
    keep = ("name", "title", "credit_text", "credit_url", "licence", "seconds", "layout", "gaming_layout")
    return [{k: s[k] for k in keep if k in s} for s in load_samples()]


def _sample(name: str) -> dict | None:
    return next((s for s in load_samples() if s.get("name") == name), None)


def _under_data(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else Path(RUNTIME.data_dir) / path


def _link_or_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


def _new_video_id() -> str:
    # The same "local_<12 hex>" shape an imported file gets, so every route
    # that checks ids (safe_name) and the pipeline's local source path read
    # it as they read any upload.
    return "local_" + secrets.token_hex(6)


def _from_browser(path: Path) -> bool:
    """True when a saved transcript was made through the page (source
    "browser/..."). Any other one (a local Whisper run) is not copied; the run
    then transcribes through Gemini."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and str(data.get("source") or "").startswith("browser/")


def prepare_sample(entry: dict, visitor: str) -> tuple[str, str]:
    """(video id, title): the sample under a new per-visitor id."""
    data_dir = Path(RUNTIME.data_dir)
    src = _under_data(str(entry.get("file") or ""))
    if not src.is_file():
        raise HTTPException(503, "The sample is not on the server yet. Upload a video instead.")
    vid = _new_video_id()
    _link_or_copy(src, data_dir / "downloads" / f"{vid}{src.suffix.lower() or '.mp4'}")
    transcript = str(entry.get("transcript") or "")
    if transcript:
        t_src = _under_data(transcript)
        if t_src.is_file() and _from_browser(t_src):
            t_dest = data_dir / "transcripts" / f"{vid}.json"
            t_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(t_src, t_dest)
    title = str(entry.get("title") or entry.get("name"))[:200]
    d = RUNTIME.db()
    try:
        d.upsert_video(vid, title=title, duration=float(entry.get("seconds") or 0))
        visitors.add(d, visitor, vid)
    finally:
        d.close()
    return vid, title


# ---- the payload ---------------------------------------------------------------


def _clean_layout(value) -> dict | None:
    """A gaming layout from outside, cleaned, with `by: "user"`; None when
    there is none, or it has no `cam` key (nothing placed). Raises
    HTTPException(400) on boxes that are not boxes."""
    if not isinstance(value, dict) or "cam" not in value:
        return None
    from core.modes import clean_gaming

    try:
        out = clean_gaming(value)
    except ValueError as e:
        raise HTTPException(400, f"The layout boxes are not right: {e}.") from None
    out["by"] = "user"
    return out


def gaming_layout_for(options: dict, sample: dict | None) -> dict:
    """The layout this run renders with: the person's boxes, else the
    sample's saved layout, else the blurred whole-game default."""
    placed = _clean_layout(options.get("gaming_layout"))
    if placed is not None:
        return placed
    if sample is not None:
        try:
            saved = _clean_layout(sample.get("gaming_layout"))
        except HTTPException:
            saved = None  # a broken samples.json still runs, with the default
        if saved is not None:
            return saved
    return dict(BLURRED_DEFAULT)


def build_payload(video_id: str, options: dict | None, *, visitor: str, is_owner: bool,
                  sample: dict | None = None) -> dict:
    """The job payload, from the allow-list only."""
    options = options if isinstance(options, dict) else {}
    payload: dict = {"url": f"local:{video_id}", "force": True, "visitor": visitor}
    focus = " ".join(str(options.get("focus") or "").split())[:FOCUS_MAX]
    if focus:
        payload["focus"] = focus
    length = str(options.get("clip_length") or "short")
    if length not in CLIP_LENGTHS:
        raise HTTPException(400, "clip_length must be short or long.")
    if CLIP_LENGTHS[length]:
        payload["long_clips"] = True
    layout = str(options.get("layout") or "gaming")
    if layout not in LAYOUTS:
        raise HTTPException(400, GAMING_ONLY)
    payload["gaming"] = True
    payload["gaming_layout"] = gaming_layout_for(options, sample)
    if is_owner:
        payload["owner"] = True
    return payload


def options_from_job_body(body: dict) -> dict:
    """A loopback POST /jobs body (the MCP queue_video tool), as /hosted/run
    options. Only the allow-listed ideas survive. The web version makes
    gaming Shorts only: no flag means gaming, and podcast or vertical_live
    is passed on so /hosted/run refuses it with a plain message."""
    layout = "gaming"
    for key in ("podcast", "vertical_live"):
        if body.get(key) and not body.get("gaming"):
            layout = key
            break
    out = {
        "focus": body.get("focus") or "",
        "clip_length": "long" if body.get("long_clips") else "short",
        "layout": layout,
    }
    if isinstance(body.get("gaming_layout"), dict):
        out["gaming_layout"] = body["gaming_layout"]
    return out


# ---- routes --------------------------------------------------------------------


@router.post("/hosted/run")
def run(body: RunIn, request: Request):
    visitor = request.scope.get("ck_visitor")
    if not visitor:
        raise HTTPException(400, "Reload the page and try again.")
    is_owner = owner.request_is_owner(request)
    source = str(body.source or "").strip()
    kind, _, name = source.partition(":")
    if kind not in ("sample", "upload") or not name:
        raise HTTPException(403, NO_DOWNLOADS)

    d = RUNTIME.db()
    try:
        if visitors.active_job(d, visitor) is not None:
            raise HTTPException(409, "You already have a video in line. Wait for it to finish first.")
        waiting = d.conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status = 'queued' AND type = 'process'"
        ).fetchone()[0]
        if waiting >= limits.max_waiting():
            raise HTTPException(503, BUSY)
        if kind == "upload" and not visitors.owns_video(d, visitor, name):
            raise HTTPException(404, "Not part of the web demo.")
    finally:
        d.close()

    entry = _sample(name) if kind == "sample" else None
    if kind == "sample" and entry is None:
        raise HTTPException(404, "There is no sample with that name.")
    # The options are checked before a limit is charged, so a refused
    # request costs no run.
    build_payload("check", body.options, visitor=visitor, is_owner=is_owner, sample=entry)
    if not is_owner:
        if not limits.peek("run_visitor", visitor):
            raise HTTPException(429, "That is all the runs for today on this page. Open the finished example.")
        # An AI Chat tool call (internal) carries the page's own address, so
        # it is charged to the same network as a run from the page.
        ip = visitors.client_ip(request.scope)
        if not limits.allow("run_ip", ip):
            raise HTTPException(429, "That is all the runs for today from this network. Open the finished example.")
        limits.hit("run_visitor", visitor)

    if kind == "sample":
        video_id, title = prepare_sample(entry, visitor)
    else:
        video_id = name
        d = RUNTIME.db()
        try:
            row = d.conn.execute("SELECT title FROM videos WHERE video_id = ?", (video_id,)).fetchone()
            title = (row[0] if row else "") or video_id
        finally:
            d.close()

    payload = build_payload(video_id, body.options, visitor=visitor, is_owner=is_owner, sample=entry)
    d = RUNTIME.db()
    try:
        job_id = d.add_job("process", json.dumps(payload), video_id=video_id, title=title)
        visitors.add(d, visitor, video_id, job_id)
    finally:
        d.close()
    if RUNTIME.worker is not None:
        RUNTIME.worker.notify()
    return {"job_id": job_id, "video_id": video_id}


PROBE_TIMEOUT_S = 60


def _ffprobe(args: list[str]) -> str:
    """ffprobe's answer, or "" when it fails or takes too long."""
    from core.binaries import ffprobe

    try:
        r = subprocess.run([ffprobe(), "-v", "error", *args], capture_output=True, text=True,
                           timeout=PROBE_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _seconds(path: Path) -> float:
    try:
        return float(_ffprobe(["-show_entries", "format=duration", "-of", "csv=p=0", str(path)]) or 0)
    except ValueError:
        return 0.0


def _probe(path: Path) -> tuple[str, float]:
    """(video codec, seconds), or ("", 0) when there is no video stream.
    The seconds are what the container's header says, so _import checks the
    imported copy again."""
    codec = _ffprobe(["-select_streams", "v:0", "-show_entries", "stream=codec_name",
                      "-of", "csv=p=0", str(path)])
    if not codec:
        return "", 0.0
    return codec.splitlines()[0], _seconds(path)


def _import(raw: Path, visitor: str, title: str) -> str:
    """The existing local import's steps (server/api.py /videos/local): the
    ffprobe check, then import_local_source into downloads/ under a
    local_<id>. Raises HTTPException with a plain message."""
    from video.encoding import import_local_source

    cap = limits.upload_max_seconds()
    too_long = f"That video is longer than {cap // 60} minutes. Upload a shorter one."
    codec, seconds = _probe(raw)
    if not codec:
        raise HTTPException(400, "That file doesn't look like a video.")
    if seconds > cap + 1:
        raise HTTPException(400, too_long)
    vid = _new_video_id()
    dest = Path(RUNTIME.data_dir) / "downloads" / f"{vid}.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The header's length can lie: the copy stops just past the cap, and the
    # copy's own length is what is checked and kept.
    if not import_local_source(raw, dest, codec, max_seconds=cap + 2):
        raise HTTPException(400, "Couldn't convert this file. Export it as MP4 (H.264) and try again.")
    real = _seconds(dest)
    if real > cap + 1:
        discard(dest)
        raise HTTPException(400, too_long)
    seconds = real or seconds
    d = RUNTIME.db()
    try:
        d.upsert_video(vid, title=title, duration=seconds)
        visitors.add(d, visitor, vid)
    finally:
        d.close()
    return vid


@router.put("/hosted/upload")
async def upload(request: Request, name: str = ""):
    visitor = request.scope.get("ck_visitor")
    if not visitor:
        raise HTTPException(400, "Reload the page and try again.")
    suffix = Path(name).suffix.lower()
    if suffix not in UPLOAD_SUFFIXES:
        raise HTTPException(400, "Upload an MP4, MOV, WebM or MKV file.")
    cap = limits.upload_max_bytes()
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > cap:
        raise HTTPException(413, f"That file is bigger than {cap // (1024 * 1024)} MB.")
    folder = Path(RUNTIME.data_dir) / "hosted" / visitor
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < limits.min_free_bytes():
        raise HTTPException(503, BUSY)
    # Looked at here, counted only once the file is in: a refused file (too
    # long, not a video) costs no upload.
    ip = None if owner.request_is_owner(request) else visitors.client_ip(request.scope)
    if ip is not None and not limits.peek("upload_ip", ip):
        raise HTTPException(429, "That is all the uploads for today from this network. Try the sample.")

    raw = folder / f"{secrets.token_hex(8)}{suffix}"
    written = 0
    try:
        with raw.open("wb") as f:
            async for chunk in request.stream():
                written += len(chunk)
                if written > cap:
                    raise HTTPException(413, f"That file is bigger than {cap // (1024 * 1024)} MB.")
                f.write(chunk)
        if written == 0:
            raise HTTPException(400, "The file was empty.")
        title = (Path(name).stem or "Upload")[:200]
        vid = await run_in_threadpool(_import, raw, visitor, title)
        if ip is not None:
            limits.hit("upload_ip", ip)
    finally:
        # The import made its own copy in downloads/, and the 24 h clean-up
        # removes the folder; a raw upload is not kept beside it.
        discard(raw)
    return {"video_id": vid, "title": title}
