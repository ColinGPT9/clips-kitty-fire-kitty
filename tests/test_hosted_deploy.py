"""Clips Kitty Fire Kitty's server scripts and hosting config (deploy/, firebase.json).

There is no Linux server in CI, so these read the scripts: who the engine
runs as, that nothing HyperFrames-only is installed (the web page does not
offer animations), the package lock wait, the page's media policy, and the
owner's runbook steps.
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
SETUP = (DEPLOY / "setup-lightsail.sh").read_text(encoding="utf-8")
UNIT = (DEPLOY / "clips-kitty-fire-kitty.service.template").read_text(encoding="utf-8")
EXAMPLE = (DEPLOY / "public-example.sh").read_text(encoding="utf-8")
SAMPLE = (DEPLOY / "make-sample.sh").read_text(encoding="utf-8")
RUNBOOK = (ROOT / "docs" / "HOSTED-SETUP.md").read_text(encoding="utf-8")


# ---- the engine's own user ----------------------------------------------------


def test_engine_runs_as_its_own_user_not_the_login_user():
    # The login user (ubuntu) may sudo anything on Lightsail's image.
    assert re.search(r"^ENGINE_USER=ckengine$", SETUP, re.M)
    assert 's|@USER@|$ENGINE_USER|g' in SETUP
    assert "@USER@|$LOGIN_USER" not in SETUP
    assert "User=@USER@" in UNIT and "Environment=HOME=@HOME@" in UNIT
    assert "ProtectHome=read-only" in UNIT


def test_the_login_user_owns_nothing_the_engine_writes():
    assert not re.search(r'install[^\n]*-o "\$LOGIN_USER"', SETUP)
    assert "usermod" not in SETUP
    # An older server's data changes hands on the next run.
    assert 'chown -R --from="$LOGIN_USER" "$ENGINE_USER" "$DATA"' in SETUP


def test_the_engine_reads_the_code_but_cannot_change_it():
    assert 'chmod -R o+rX,o-w "$REPO"' in SETUP
    assert 'setfacl -m "u:$ENGINE_USER:--x"' in SETUP
    assert 'test -w "$REPO/main.py"' in SETUP


# ---- no HyperFrames on the server ---------------------------------------------


@pytest.mark.parametrize("text", [SETUP, UNIT], ids=["setup", "unit"])
def test_server_installs_nothing_for_hyperframes(text):
    # The web page offers no animations, so the server has no HyperFrames, no
    # Node, no render user and no sudo rule for its wrapper.
    lower = text.lower()
    for word in ("hyperframes", "ckrender", "render wrapper", "clips-kitty-fire-kitty-render",
                 "ck_render", "nodesource", "nodejs", "clips_studio_node", "sudoers", "visudo",
                 "chrome", "libnss3", "gnupg"):
        assert word not in lower, word
    assert not (DEPLOY / "clips-kitty-fire-kitty-render.sh").exists()


def test_setup_steps_are_numbered_in_order():
    steps = re.findall(r"^# ---- (\d+)\. ", SETUP, re.M)
    assert steps == [str(n) for n in range(len(steps))], steps


# ---- packages -----------------------------------------------------------------


def test_every_apt_get_waits_for_the_package_lock():
    calls = re.findall(r"^\s*apt-get\b.*$", SETUP, re.M)
    assert calls
    assert all('"${APT_WAIT[@]}"' in c for c in calls), calls
    assert "DPkg::Lock::Timeout=600" in SETUP


# ---- the page's security header -----------------------------------------------


def test_csp_lets_the_page_measure_a_video_before_upload():
    hosting = json.loads((ROOT / "firebase.json").read_text(encoding="utf-8"))["hosting"]
    csp = next(h["value"] for block in hosting["headers"] for h in block["headers"]
               if h["key"] == "Content-Security-Policy")
    media = next(p.strip() for p in csp.split(";") if p.strip().startswith("media-src"))
    assert media.split()[1:] == ["blob:", "https://<engine-host>"]


# ---- the finished example -----------------------------------------------------


def _listing_script() -> str:
    return re.search(r"<<'PY'\n(.*?)\nPY\n", EXAMPLE, re.S).group(1)


def test_public_example_lists_only_videos_with_clips(tmp_path):
    db = tmp_path / "state.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE videos (video_id TEXT PRIMARY KEY, channel_id TEXT, title TEXT,
            status TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE clips (id INTEGER PRIMARY KEY, video_id TEXT);
        INSERT INTO videos VALUES ('local_old', '', 'Old run', 'done', '2026-11-27T10:00', '2026-11-27T10:00:00');
        INSERT INTO videos VALUES ('local_new', '', 'GTA 6 sample', 'done', '2026-11-28T10:00', '2026-11-28T10:00:00');
        INSERT INTO videos VALUES ('local_none', '', 'No clips', 'failed', '2026-11-28T11:00', '2026-11-28T11:00:00');
        INSERT INTO clips (video_id) VALUES ('local_old'), ('local_new'), ('local_new');
    """)
    c.commit()
    c.close()
    script = tmp_path / "list.py"
    script.write_text(_listing_script(), encoding="utf-8")
    out = subprocess.run([sys.executable, str(script), str(db)], capture_output=True, text=True, check=True).stdout
    rows = [line.split("\t") for line in out.strip().splitlines()]
    assert [r[0] for r in rows] == ["local_new", "local_old"]
    assert rows[0][1] == "2 clips"


def test_public_example_has_a_runbook_step():
    assert "sudo bash deploy/public-example.sh" in RUNBOOK
    assert "CK_PUBLIC_VIDEO_IDS=%s" in EXAMPLE


def _sample_script() -> str:
    return re.search(r"<<'PY'[^\n]*\n(.*?)\nPY\n", SAMPLE, re.S).group(1)


def _videos_db(path, with_duration=True):
    c = sqlite3.connect(path)
    extra = ", duration REAL DEFAULT 0" if with_duration else ""
    c.execute("CREATE TABLE videos (video_id TEXT PRIMARY KEY, title TEXT" + extra + ")")
    if with_duration:
        c.execute("INSERT INTO videos VALUES ('local_abc123def456', 'gta6_sample', 540.04)")
    else:
        c.execute("INSERT INTO videos VALUES ('local_abc123def456', 'gta6_sample')")
    c.commit()
    c.close()


def test_make_sample_writes_a_samples_file_the_engine_reads(tmp_path):
    db = tmp_path / "state.db"
    _videos_db(db)
    script = tmp_path / "sample.py"
    script.write_text(_sample_script(), encoding="utf-8")
    out = tmp_path / "samples.json"
    credit = 'Video by "Someone" \u00e9t\u00e9, CC BY'
    subprocess.run([sys.executable, str(script), str(db), "local_abc123def456", str(out), "gta6",
                    "GTA 6 sample", credit, "https://www.youtube.com/watch?v=x"],
                   capture_output=True, text=True, check=True)
    entry = json.loads(out.read_text(encoding="utf-8"))["samples"][0]
    # The fields hosted/inputs.py reads, and a name its SAMPLE_NAME_RE accepts.
    assert re.match(r"^[a-z0-9][a-z0-9_-]{0,40}$", entry["name"])
    assert entry["file"] == "samples/gta6.mp4"
    assert entry["transcript"] == "samples/gta6.transcript.json"
    assert entry["seconds"] == 540.0
    assert entry["credit_text"] == credit and entry["licence"] == "CC BY"


def test_make_sample_refuses_a_video_the_engine_does_not_know(tmp_path):
    db = tmp_path / "state.db"
    _videos_db(db, with_duration=False)
    script = tmp_path / "sample.py"
    script.write_text(_sample_script(), encoding="utf-8")
    out = tmp_path / "samples.json"
    r = subprocess.run([sys.executable, str(script), str(db), "local_000000000000", str(out), "gta6",
                        "GTA 6 sample", "Video by someone, CC BY", "https://example.com"],
                       capture_output=True, text=True)
    assert r.returncode != 0 and not out.exists()


def test_make_sample_keeps_the_credit_off_the_repo_and_has_a_runbook_step():
    assert "sudo bash deploy/make-sample.sh" in RUNBOOK
    assert RUNBOOK.index("deploy/make-sample.sh") < RUNBOOK.index("sudo bash deploy/public-example.sh <video-id>")
    # The credit comes in as an argument on the server; the script names no creator.
    assert "youtube.com" not in SAMPLE
    assert 'credit_text="$2"' in SAMPLE and 'credit_url="$3"' in SAMPLE
    assert 'install -o "$ENGINE_USER" -g "$ENGINE_USER" -m 0600' in SAMPLE


# ---- the owner's runbook ------------------------------------------------------


def test_runbook_switches_actions_off_before_the_push():
    assert "Disable actions" in RUNBOOK
    assert RUNBOOK.index("Disable actions") < RUNBOOK.index('"go for the push"')


def test_teardown_removes_the_debug_token_and_the_key():
    after = RUNBOOK.split("## After judging", 1)[1]
    assert "Manage debug tokens" in after and "delete every token" in after
    assert "Delete all connections" in after  # the YouTube sign-in


# ---- no AI model on the server ------------------------------------------------

HOSTED_REQS = DEPLOY / "requirements-hosted.txt"
# requirements.txt entries the server leaves out: local AI models, the packages
# that carry one, and GPU-only packages. yt-dlp stays (imported at start-up,
# never called: the web version takes uploads only).
EXCLUDED = {"faster-whisper", "nvidia-cublas-cu12", "ultralytics", "rapidocr-onnxruntime",
            "onnxruntime", "piper-tts", "python-speech-features", "nvidia-ml-py"}
NEVER_ON_SERVER = EXCLUDED | {"torch", "torchvision"}
# Named only on the server: the desktop gets these through a model package it
# installs (Pillow comes with torch and ultralytics), the server has none.
SERVER_ONLY = {"pillow"}


def _requirements(path: Path) -> dict[str, str]:
    """{normalised name: the whole requirement line} for every requirement in a file."""
    out = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name = re.match(r"[A-Za-z0-9_.-]+", line).group(0)
        out[re.sub(r"[-_.]+", "-", name).lower()] = re.sub(r"\s+", " ", line)
    return out


def _setup_step(number: int) -> str:
    return re.search(rf"^# ---- {number}\. .*?(?=^# ---- \d+\. |\Z)", SETUP, re.M | re.S).group(0)


def test_hosted_requirements_are_the_desktop_ones_without_models():
    desktop = _requirements(ROOT / "requirements.txt")
    hosted = _requirements(HOSTED_REQS)
    assert not set(hosted) & NEVER_ON_SERVER, set(hosted) & NEVER_ON_SERVER
    # Every name it leaves out is a real desktop entry (no typo hides one).
    assert EXCLUDED <= set(desktop)
    # Same lines as the desktop file, and nothing else left out.
    assert not SERVER_ONLY & set(desktop)
    assert {k: v for k, v in hosted.items() if k not in SERVER_ONLY} == {
        k: v for k, v in desktop.items() if k not in EXCLUDED}
    assert SERVER_ONLY <= set(hosted)
    for kept in ("yt-dlp", "yt-dlp-ejs", "opencv-python", "fastapi", "uvicorn", "pyyaml", "pyjwt"):
        assert kept in hosted, kept


def test_setup_installs_only_the_hosted_requirements():
    assert '-r "$REPO/deploy/requirements-hosted.txt"' in SETUP
    assert "requirements.txt\"" not in SETUP.replace("requirements-hosted.txt\"", "")
    # No fetch script runs (a comment may name the desktop's FFmpeg one).
    assert not re.search(r"^[^#\n]*fetch_", SETUP, re.M)
    assert "download.pytorch.org" not in SETUP and "YOLO(" not in SETUP
    for line in re.findall(r'^.*pip" install .*$', SETUP, re.M):
        assert "torch" not in line and "ultralytics" not in line, line


def test_setup_removes_model_packages_and_files_left_from_an_older_server():
    step = _setup_step(7)
    uninstall = re.search(r'pip" uninstall -y -q \\\n(.*?)2>/dev/null', step, re.S).group(1)
    names = {re.sub(r"[-_.]+", "-", n).lower() for n in uninstall.replace("\\", " ").split()}
    assert NEVER_ON_SERVER <= names, NEVER_ON_SERVER - names
    assert "yt-dlp" not in names
    for path in ('"$REPO/models"', '"$REPO/vendor/whisper"', '"$REPO"/yolov8n*.pt',
                 '"$ENGINE_HOME/.cache/huggingface"'):
        assert path in step, path
    assert 'rm -f "$REPO"/.venv/lib/python3*/site-packages/cv2/data/haarcascade_*.xml' in step


def test_setup_stops_if_any_model_file_is_left():
    step = _setup_step(7)
    assert 'find "$REPO" "$ENGINE_HOME" "$DATA"' in step
    for pattern in ("'*.onnx'", "'*.pt'", "'*.pth'", "'*.safetensors'", "'haarcascade_*.xml'",
                    "'model.bin'"):
        assert pattern in step, pattern
    assert '[ -z "$models" ] || fail' in step
    assert step.rstrip().endswith('echo "No AI model is installed on this server."')
    # The check comes after the install and the clean-up, before the engine starts.
    assert SETUP.index("requirements-hosted.txt\"\n") < SETUP.index("find \"$REPO\"") \
        < SETUP.index("systemctl restart clips-kitty-fire-kitty.service")


def test_setup_adds_a_two_gigabyte_swap_file_once():
    step = _setup_step(1)
    assert "swap" in step.splitlines()[0]
    assert "[ ! -f /swapfile ]" in step and "fallocate -l 2G /swapfile" in step
    assert "chmod 600 /swapfile" in step and "mkswap /swapfile" in step
    assert "grep -q '^/swapfile ' /etc/fstab ||" in step
    assert "vm.swappiness=10" in step and "/etc/sysctl.d/99-clips-kitty.conf" in step


def test_setup_tries_the_engine_imports_before_waiting_for_it():
    check = 'python -c "import main; from server.api import create_app"'
    assert check in SETUP
    assert SETUP.index(check) < SETUP.index("systemctl restart clips-kitty-fire-kitty.service") \
        < SETUP.index("http://127.0.0.1:8765/health")


def test_unit_caps_memory_for_the_four_gigabyte_plan():
    assert re.search(r"^MemoryMax=3G$", UNIT, re.M)
    assert re.search(r"^MemoryHigh=2600M$", UNIT, re.M)
    assert re.search(r"^Restart=always$", UNIT, re.M)
    assert "MemoryMax=14G" not in UNIT


def test_runbook_names_the_four_gigabyte_plan_and_no_model_download():
    plan = RUNBOOK.split("### 5. Make the Lightsail server", 1)[1].split("\n### ", 1)[0]
    assert "**$24 a month** plan (4 GB memory, 2 vCPUs)" in plan
    assert "about $14 until judging ends on Dec 16" in plan
    assert "$84" not in RUNBOOK and "16 GB" not in RUNBOOK
    assert "downloads no AI models" in RUNBOOK
    for word in ("Whisper", "YOLO", "TalkNet", "yt-dlp", chr(0x2014)):
        assert word not in RUNBOOK, word


def test_engine_imports_without_any_model_package(tmp_path):
    # The engine's start-up imports must not need a package the server leaves out.
    for mod in ("fastapi", "cv2", "yaml", "yt_dlp", "numpy"):
        pytest.importorskip(mod)
    blocked = ["torch", "torchvision", "faster_whisper", "ctranslate2", "ultralytics",
               "rapidocr_onnxruntime", "onnxruntime", "piper", "python_speech_features", "pynvml"]
    code = (
        "import sys, importlib.abc\n"
        f"BLOCKED = {blocked!r}\n"
        "class Block(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in BLOCKED:\n"
        "            raise ImportError('not on the server: ' + name)\n"
        "sys.meta_path.insert(0, Block())\n"
        "import main\n"
        "from server.api import create_app\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in BLOCKED)\n"
        "assert not loaded, loaded\n"
        "print('ok')\n"
    )
    env = {**os.environ, "CLIPS_KITTY_HOSTED": "1", "CLIPS_STUDIO_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                       env=env, timeout=300)
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stderr[-2000:]


# ---- shell syntax (where bash is installed) -----------------------------------


@pytest.mark.parametrize("name", ["setup-lightsail.sh", "owner-setup.sh", "public-example.sh",
                                  "make-sample.sh"])
def test_scripts_parse(name):
    bash = shutil.which("bash")
    if not bash or "system32" in bash.lower():  # WSL's bash can't read Windows paths
        pytest.skip("no bash here")
    assert b"\r" not in (DEPLOY / name).read_bytes()
    r = subprocess.run([bash, "-n", str(DEPLOY / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_setup_installs_the_va_api_libraries_ffmpeg_needs_to_fall_back():
    # The engine decodes with -hwaccel auto. The pinned FFmpeg build aborts
    # (an implib assertion) when libva-drm.so.2 is missing, instead of falling
    # back to software decoding on a server with no GPU.
    install = SETUP.split('install -y -q', 1)[1].split('\n\n', 1)[0]
    assert 'libva2' in install and 'libva-drm2' in install
