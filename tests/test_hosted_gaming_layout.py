"""Clips Kitty Fire Kitty makes gaming Shorts only, from the layout the person
placed in the page's picker (hosted/inputs.py, DESIGN-R3 part C).

The payload carries the cleaned layout with `by: "user"`, so no model ever
looks for the webcam; an upload with no boxes gets the whole game over a
blurred background; a sample with none gets its saved layout; any other
layout is refused; the page sees the sample's layout; a retry keeps it; and
make-sample.sh takes only a transcript Gemini made in the browser.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_hosted_run import add_video, hdr, hosted, payload_of  # noqa: F401  (hosted is a fixture)

ROOT = Path(__file__).resolve().parent.parent
A = "a" * 32
BLURRED = {"preset": "blurred", "cam": None, "by": "user", "panels": []}
SAMPLE_LAYOUT = {"preset": "split", "order": "cam_top", "divider": 0.45, "game_fit": "fill",
                 "game_align": "center", "safe": "all", "cam": [0.012, 0.66, 0.17, 0.34],
                 "panels": [], "by": "user"}
PLACED = {"preset": "split", "order": "cam_top", "divider": 0.4, "cam": [0.0, 0.0, 0.25, 0.3],
          "game_fit": "fill", "by": "video", "secret": "dropped"}


def write_sample(h, layout=True):
    src = h.data / "samples" / "gta6.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"\x00" * 1024)
    entry = {"name": "gta6", "title": "GTA 6 sample", "file": "samples/gta6.mp4", "seconds": 540,
             "credit_text": "Video by someone, CC BY", "credit_url": "https://example.com/v", "licence": "CC BY"}
    if layout:
        entry.update(layout="gaming", gaming_layout=SAMPLE_LAYOUT)
    (h.data / "samples.json").write_text(json.dumps({"samples": [entry]}), encoding="utf-8")


def run(h, source, options=None):
    body = {"source": source}
    if options is not None:
        body["options"] = options
    return h.client.post("/hosted/run", headers=hdr(), json=body)


def test_the_payload_carries_the_placed_layout_cleaned_and_by_the_user(hosted):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"gaming_layout": PLACED})
    assert r.status_code == 200, r.text
    payload = payload_of(hosted, r.json()["job_id"])
    assert payload["gaming"] is True
    assert payload["gaming_layout"] == {"by": "user", "cam": [0.0, 0.0, 0.25, 0.3], "preset": "split",
                                        "order": "cam_top", "divider": 0.4, "game_fit": "fill"}


def test_the_web_pickers_youtube_shorts_safe_zone_is_kept(hosted):  # noqa: F811
    # The page's picker starts on the YouTube Shorts preview (hosted/LayoutStep.tsx START).
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"gaming_layout": {**PLACED, "safe": "shorts"}})
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"]["safe"] == "shorts"


def test_no_webcam_placed_on_purpose_is_kept(hosted):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"gaming_layout": {"preset": "fullscreen", "cam": None}})
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"] == {"by": "user", "cam": None,
                                                                       "preset": "fullscreen"}


@pytest.mark.parametrize("options", [None, {}, {"gaming_layout": {"preset": "split"}}])
def test_an_upload_with_no_boxes_gets_the_blurred_default(hosted, options):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", options)
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"] == BLURRED


def test_a_sample_with_no_boxes_gets_its_saved_layout(hosted):  # noqa: F811
    write_sample(hosted)
    r = run(hosted, "sample:gta6")
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"] == SAMPLE_LAYOUT


def test_placed_boxes_win_over_the_samples_layout(hosted):  # noqa: F811
    write_sample(hosted)
    r = run(hosted, "sample:gta6", {"gaming_layout": {"preset": "fullscreen", "cam": None}})
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"]["preset"] == "fullscreen"


def test_a_sample_saved_without_a_layout_gets_the_blurred_default(hosted):  # noqa: F811
    write_sample(hosted, layout=False)
    r = run(hosted, "sample:gta6")
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"] == BLURRED


@pytest.mark.parametrize("layout", ["standard", "podcast", "vertical_live"])
def test_other_layouts_are_refused(hosted, layout):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"layout": layout})
    assert r.status_code == 400
    assert r.json()["detail"] == "The web version makes gaming Shorts only."


def test_boxes_that_are_not_boxes_are_refused(hosted):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"gaming_layout": {"cam": [2, 2, 5, 5]}})
    assert r.status_code == 400
    assert "layout boxes" in r.json()["detail"]


def test_the_page_sees_the_samples_layout(hosted):  # noqa: F811
    write_sample(hosted)
    samples = hosted.client.get("/hosted/session", headers=hdr()).json()["samples"]
    assert samples[0]["layout"] == "gaming"
    assert samples[0]["gaming_layout"] == SAMPLE_LAYOUT
    assert "file" not in samples[0] and "transcript" not in samples[0]


def test_a_retry_keeps_the_layout(hosted):  # noqa: F811
    add_video(hosted, A, "local_aaaaaaaaaaaa")
    r = run(hosted, "upload:local_aaaaaaaaaaaa", {"gaming_layout": PLACED})
    job_id = r.json()["job_id"]
    d = hosted.db()
    try:
        d.conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job_id,))
        d.conn.commit()
    finally:
        d.close()
    r = hosted.client.post(f"/jobs/{job_id}/retry", headers=hdr())
    assert r.status_code == 200, r.text
    assert payload_of(hosted, r.json()["job_id"])["gaming_layout"] == payload_of(hosted, job_id)["gaming_layout"]


def test_options_from_job_body_is_gaming_with_no_flag():
    pytest.importorskip("fastapi")
    from hosted.inputs import options_from_job_body

    assert options_from_job_body({"url": "sample:gta6"})["layout"] == "gaming"
    assert options_from_job_body({"url": "sample:gta6", "gaming": True})["layout"] == "gaming"
    assert options_from_job_body({"url": "sample:gta6", "podcast": True})["layout"] == "podcast"
    layout = {"cam": None}
    assert options_from_job_body({"url": "upload:x", "gaming_layout": layout})["gaming_layout"] == layout


def test_the_example_samples_file_carries_the_preset():
    raw = json.loads((ROOT / "deploy" / "samples.example.json").read_text(encoding="utf-8"))
    entry = raw["samples"][0]
    assert entry["seconds"] == 540
    assert entry["layout"] == "gaming" and entry["gaming_layout"] == SAMPLE_LAYOUT


# ---- make-sample.sh -----------------------------------------------------------

SAMPLE_SH = (ROOT / "deploy" / "make-sample.sh").read_text(encoding="utf-8")


def _check_script() -> str:
    return re.search(r"<<'CHECK'[^\n]*\n(.*?)\nCHECK\n", SAMPLE_SH, re.S).group(1)


@pytest.mark.parametrize("transcript, ok", [
    ({"source": "browser/gemini-3.5-flash-lite", "segments": []}, True),
    ({"segments": []}, False),                       # a Whisper transcript has no source
    ({"source": "openrouter/some-model", "segments": []}, False),
    ([], False),
])
def test_make_sample_takes_only_a_transcript_gemini_made_in_the_browser(tmp_path, transcript, ok):
    script = tmp_path / "check.py"
    script.write_text(_check_script(), encoding="utf-8")
    t = tmp_path / "t.json"
    t.write_text(json.dumps(transcript), encoding="utf-8")
    r = subprocess.run([sys.executable, str(script), str(t)], capture_output=True, text=True)
    assert (r.returncode == 0) is ok


def test_make_sample_checks_the_transcript_before_writing_anything():
    assert SAMPLE_SH.index("<<'CHECK'") < SAMPLE_SH.index("<<'PY'") < SAMPLE_SH.index("install -o")
    assert '"gaming_layout"' in SAMPLE_SH and '"cam": [0.012, 0.66, 0.17, 0.34]' in SAMPLE_SH
