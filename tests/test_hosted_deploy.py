"""Clips Kitty Fire Kitty's server scripts and hosting config (deploy/, firebase.json).

There is no Linux server in CI, so these read the scripts: who the engine
runs as, where HyperFrames may write in its sandbox, the package lock wait,
the page's media policy, and the owner's runbook steps.
"""

import json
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
WRAPPER = (DEPLOY / "clips-kitty-fire-kitty-render.sh").read_text(encoding="utf-8")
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


def test_only_the_engine_user_gets_the_wrapper_sudo_line():
    line = re.search(r"printf '# Clips Kitty Fire Kitty: the engine may run.*?>\"\$tmp_sudoers\"", SETUP, re.S)
    assert line and '"$RENDER_USER" "$ENGINE_USER" "$WRAPPER"' in line.group(0)


def test_the_login_user_owns_nothing_the_engine_writes():
    assert not re.search(r'install[^\n]*-o "\$LOGIN_USER"', SETUP)
    assert 'usermod -aG "$GROUP" "$LOGIN_USER"' not in SETUP
    assert 'usermod -aG "$GROUP" "$ENGINE_USER"' in SETUP
    # An older server's data changes hands on the next run.
    assert 'chown -R --from="$LOGIN_USER" "$ENGINE_USER" "$DATA"' in SETUP


def test_the_engine_reads_the_code_but_cannot_change_it():
    assert 'chmod -R o+rX,o-w "$REPO"' in SETUP
    assert 'setfacl -m "u:$ENGINE_USER:--x"' in SETUP
    assert 'test -w "$REPO/main.py"' in SETUP


# ---- HyperFrames in the sandbox -----------------------------------------------


def test_render_sandbox_writes_only_where_it_may():
    # The cache under /opt is root's: no lock there, history and fonts elsewhere.
    assert "--setenv=HYPERFRAMES_RENDER_LOCK=off" in WRAPPER
    assert '--setenv="HYPERFRAMES_HISTORY_ROOT=$STATE/history"' in WRAPPER
    assert '--setenv="HYPERFRAMES_FONT_CACHE_DIR=$STATE/fonts"' in WRAPPER
    assert re.search(r"^STATE=/var/cache/clips-kitty-fire-kitty-render$", WRAPPER, re.M)
    assert re.search(r"^RENDER_STATE=/var/cache/clips-kitty-fire-kitty-render$", SETUP, re.M)
    assert '-p "ReadWritePaths=${writable[*]} $STATE"' in WRAPPER
    # strict keeps /dev/shm usable for Chrome; ReadOnlyPaths=/ did not.
    assert "-p ProtectSystem=strict" in WRAPPER
    assert "ReadOnlyPaths=/ " not in WRAPPER and "ReadOnlyPaths=/\\" not in WRAPPER
    assert '-o "$RENDER_USER" -g "$GROUP" -m 0700 "$RENDER_STATE"' in SETUP


def test_setup_checks_a_real_render_not_just_the_version():
    check = SETUP.split("# ---- 14.", 1)[1]
    assert "hf.make(" in check and "hf.skeleton(" in check
    assert 'sudo -u "$ENGINE_USER"' in check
    assert "-- --version" not in check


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
    assert "revoke the API key" in after


# ---- shell syntax (where bash is installed) -----------------------------------


@pytest.mark.parametrize("name", ["setup-lightsail.sh", "clips-kitty-fire-kitty-render.sh",
                                  "owner-setup.sh", "public-example.sh", "make-sample.sh"])
def test_scripts_parse(name):
    bash = shutil.which("bash")
    if not bash or "system32" in bash.lower():  # WSL's bash can't read Windows paths
        pytest.skip("no bash here")
    assert b"\r" not in (DEPLOY / name).read_bytes()
    r = subprocess.run([bash, "-n", str(DEPLOY / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
