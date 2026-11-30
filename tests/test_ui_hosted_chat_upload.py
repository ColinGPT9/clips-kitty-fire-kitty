"""Clips Kitty Fire Kitty: a video attached in AI Chat starts the Make Shorts
upload flow, and the page says "Made with Clips Kitty" instead of inviting
downloads of the desktop app.

The selectors below are the contract the demo recorder uses: keep them.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "ui" / "src" / "renderer" / "src"
ASSISTANT = (SRC / "components" / "Assistant.tsx").read_text(encoding="utf-8")
HOSTED_APP = (SRC / "hosted" / "HostedApp.tsx").read_text(encoding="utf-8")
CHAT_RUN = (SRC / "hosted" / "chatRun.ts").read_text(encoding="utf-8")
HOSTED_HTML = (ROOT / "ui" / "src" / "renderer" / "hosted.html").read_text(encoding="utf-8")
ENDED = (ROOT / "deploy" / "ended.html.template").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_dock_has_the_contract_selectors():
    for want in (
        "aria-label={t('Attach a video')}",
        'accept="video/mp4,video/*"',
        'data-testid="chat-video-input"',
        "aria-label={t('Attached video')}",
        "aria-label={t('Remove the attached video')}",
        'data-testid="chat-run-status"',
    ):
        assert want in ASSISTANT, want


def test_every_new_dock_piece_is_behind_hosted_chat():
    # The attach button and input, the chip, and the status lines each sit in
    # a hostedChat branch, so the desktop app's box is unchanged.
    assert "{hostedChat && (\n          <>\n            <button" in ASSISTANT
    assert "{hostedChat && attached && (" in ASSISTANT
    assert "{hostedChat && turn.runStatus ? (" in ASSISTANT
    assert "if (hostedChat && attached) {" in ASSISTANT
    # The send button also takes a message that is only a video.
    assert "disabled={busy || (!input.trim() && !(hostedChat && attached))}" in ASSISTANT
    # The import is the hosted module, like the YouTube Shorts ones above it.
    assert "import { requestChatRun } from '../hosted/chatRun'" in ASSISTANT


def test_the_page_takes_the_dock_file_into_the_same_upload_flow():
    # One pickFile for the form and AI Chat; the run gets the typed focus.
    assert "const pickFile = async (file: File | undefined, flow: ChatFlow | null = null)" in HOSTED_APP
    assert "setFocus(focusFromRequest(req.text))" in HOSTED_APP
    assert "void pickFile(req.file, flow)" in HOSTED_APP
    assert "return onChatRun((req) => startFromChatRef.current(req))" in HOSTED_APP
    # The form still calls it with the file alone.
    assert "void pickFile(f)" in HOSTED_APP
    # The same picker and run start: no new engine route.
    assert HOSTED_APP.count("<LayoutStep") == 1
    assert HOSTED_APP.count("hostedFetch('/hosted/run'") == 1
    assert "/hosted/chat" not in HOSTED_APP


def test_the_last_line_is_a_count_not_a_list():
    assert "Made ${n} ${n === 1 ? 'Short' : 'Shorts'} from a ${m}-minute video." in CHAT_RUN
    assert "madeLine(count, minutes)" in HOSTED_APP


def test_chat_run_module_stays_out_of_the_desktop_app():
    # Only the hosted page and the hostedChat branches of Assistant use it.
    users = [p for p in SRC.rglob("*.ts*") if "chatRun" in p.read_text(encoding="utf-8", errors="ignore")
             and "__tests__" not in p.parts]
    names = sorted(p.name for p in users)
    # (assistantChat.ts only names it in the comment on ChatTurn.runStatus.)
    assert names == ["Assistant.tsx", "HostedApp.tsx", "assistantChat.ts"], names
    assert "import" not in [line.split()[0] for line in (SRC / "lib" / "assistantChat.ts").read_text(
        encoding="utf-8").splitlines() if "chatRun" in line and line.split()]


DOWNLOAD_INVITES = ("Get the free Clips Kitty desktop app", "colingpt9.github.io/clips-studio",
                    "apps.microsoft.com", "Microsoft Store")


def test_the_page_says_made_with_clips_kitty_and_invites_no_download():
    for text in (HOSTED_APP, HOSTED_HTML, ENDED):
        for bad in DOWNLOAD_INVITES:
            assert bad not in text, bad
    assert "Made with Clips Kitty" in HOSTED_APP
    assert "Source code (AGPL-3.0)" in HOSTED_APP
    # No link to the desktop app's repository on the page either.
    assert "github.com/ColinGPT9/clips-studio" not in HOSTED_APP
    assert "Made with Clips Kitty" in ENDED
    for page in (HOSTED_HTML, ENDED):
        block = re.search(r'ld\+json">(.*?)</script>', page, re.S).group(1)
        json.loads(block.replace("__CANONICAL_URL__", "https://x.web.app/"))
    assert "Made with Clips Kitty" in HOSTED_HTML


def test_readme_says_it_is_the_web_version_of_clips_kitty():
    top = README[:README.index("\n---\n")]
    assert "The web version of [Clips Kitty](https://github.com/ColinGPT9/clips-studio)" in top
    # The whole README is Clips Kitty Fire Kitty's: no download invite
    # anywhere; the desktop app's guide and downloads stay in its own repository.
    for bad in DOWNLOAD_INVITES:
        assert bad not in README, bad
    assert "the desktop app's guide and downloads are in its own repository" in README[README.index("\n---\n"):]
    assert "\u2014" not in README
