# What was built between Nov 11 and Nov 30, 2026

Clips Kitty Fire Kitty is built on Clips Kitty, an existing open-source desktop app. The #BuildHybridAI rules allow an existing app if it is significantly updated and the entry says what was built in the submission window. This page says exactly that, from the git history.

PR numbers link to pull requests in [ColinGPT9/clips-studio](https://github.com/ColinGPT9/clips-studio), where the work is reviewed. Clips Kitty Fire Kitty's repo is pushed from the branch these commits were made on, so it carries the same commits, and every commit id below is in it. The ids differ from the same commits in Clips Kitty's own repository, because this repo's author lines use the GitHub noreply address. (If a pull request is later squash-merged into Clips Kitty, its commit there gets a new id; the ids here stay the ones in Clips Kitty Fire Kitty's history.) Commits that only raise the README's star goal or add a README badge are left out.

## 1. Before Nov 11: the existing app

Clips Kitty 2.1.0, a Windows desktop app: the pipeline (Whisper transcription, the clip-picking prompts, YOLOv8 and TalkNet framing, PANNs game sounds, RapidOCR game text, captions, gaming split layouts, sports modes), the local engine API, the MCP server over stdio, and posting. The app already had a YouTube Data API uploader (`publish/youtube_shorts.py`, added on June 11, 2026 in f06c15f2) that posts a clip straight to the user's own YouTube channel, and it already posted to other platforms through a scheduling service (added on September 19, 2026 in 1b6875fa).

**The cut-off commit** is the last commit on the branch dated before Nov 11, 2026, 00:00 Eastern time:

```
git log -1 --before=2026-11-11T00:00 HEAD
24edc484  2026-11-05  fix(i18n): translate UI attributes across components (#217)
```

781 commits lead up to it. (The next commit, b4815304 "Update GitHub star goal to 250", was made at 00:00:31 on Nov 11 and is a star-goal commit, so it is left out below.)

## 2. Built Nov 11 to 30 in Clips Kitty (then carried into Clips Kitty Fire Kitty)

From `git log --reverse 24edc484..HEAD`, star-goal and badge commits left out. The Nov 29 commits that post straight to YouTube Shorts from the web version (b2867cf5, 31985fc4, 2a40f3e7 and the follow-up fixes) are in Clips Kitty Fire Kitty only, so they are listed in section 3.

### The text box and HyperFrames (the two pieces Clips Kitty Fire Kitty builds on)

| Date | Commit | What | PR |
|---|---|---|---|
| Nov 22 | 6d791065 | MCP: `start_queue` and `clip_posts` tools for AI agents | [#288](https://github.com/ColinGPT9/clips-studio/pull/288) |
| Nov 25 | 7b0e1a7f | The text box (Ask Clips Kitty) drives the MCP tools: its own model picker, posting only on a click, `set_clip_text` | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | db07c67b | Check the box's key with the catalog's provider id (CodeQL) | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 591e6211 | The box on the Clip Editor page too, one conversation, plain replies | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | d82e1d4f | Fixes from the box's app test | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 733141c7 | The box becomes one docked panel (AI Chat) with three model dropdowns | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 2d64e002 | Animations on clips with HyperFrames, as published (`add_animation`) | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | 23782203 | HyperFrames: check a block's words, a working start for written animations | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | a530a752 | Update the box test's stand-in for the page context argument | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | fab113d4, ccb789bd, 75e1ecee, 1941095b | Merges of the text box branch into the HyperFrames branch | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 26 | b5fce33d | Check weekly for new HyperFrames versions | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 26 | 52302f44 | Run the HyperFrames check on pull requests that change its pins | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 27 | de837f61 | AI Chat: the click-through fixes from the editor build | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 27 | 6ebc98cf | Merge of the text box branch into the HyperFrames branch | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 27 | a79adcbc | AI Chat: a HyperFrames Try example | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |

The hosted page (Clips Kitty Fire Kitty) does not offer the HyperFrames animations; they stay in the desktop app.

### Fixes and other changes to the app

| Date | Commit | What | PR |
|---|---|---|---|
| Nov 14 | 20b282a8 | Drop the alpha wording: Clips Kitty is a stable release | [#241](https://github.com/ColinGPT9/clips-studio/pull/241) |
| Nov 17 | a1e6b40d | A GTA 6 stream clipping guide on the gaming page | [#252](https://github.com/ColinGPT9/clips-studio/pull/252) |
| Nov 20 | 10855c8c | Keep every chosen setting for a video added with Upload video file | [#274](https://github.com/ColinGPT9/clips-studio/pull/274) |
| Nov 20 | dc541d8c | Turn the end card off by default | [#275](https://github.com/ColinGPT9/clips-studio/pull/275) |
| Nov 20 | f2e34a14 | Bundle the GTA 6 plugin's 0.5.3 listing | [#276](https://github.com/ColinGPT9/clips-studio/pull/276) |
| Nov 20 | e940a112 | Let the catalog list apps built from Clips Kitty's own code | [#277](https://github.com/ColinGPT9/clips-studio/pull/277) |
| Nov 20 | 71e32f06 | Pin every GitHub Action to a commit | [#278](https://github.com/ColinGPT9/clips-studio/pull/278) |
| Nov 22 | b52f8ca2 | Make clips with FFmpeg 9, and fail a run whose clips all fail | [#286](https://github.com/ColinGPT9/clips-studio/pull/286) |

### README pictures (direct commits, no pull request)

| Date | Commit | What |
|---|---|---|
| Nov 17 | 0ce46953 | Show the GTA 6 reaction clipping demo above basketball |
| Nov 17 | 5aad83b3 | Clips Kitty branding on the gaming stream GIF |
| Nov 17 | 9673f24d | Show the gaming layout picker in the README |
| Nov 17 | 1ba0cadd | Center the webcam in the gaming layout screenshot |
| Nov 17 | 9cecec6b | Link the gaming demo GIF to the setup guide |
| Nov 17 | 48daccec | Make the GIF's setup guide button easier to see |
| Nov 17 | 7d4e9e53 | Reduce the size of the setup guide button |

These pictures and the gaming page live in Clips Kitty's own repository, [ColinGPT9/clips-studio](https://github.com/ColinGPT9/clips-studio). This repository's README is Clips Kitty Fire Kitty's own and does not carry them.

## 3. Built Nov 11 to 30 in Clips Kitty Fire Kitty only

Everything below is new in this repo and sits behind the hosted switch (`CLIPS_KITTY_HOSTED=1` for the engine, the hosted build for the page). The desktop app is unchanged. How it works is in [docs/HYBRID.md](HYBRID.md).

- **"Gemini in your browser", the one new LLM provider** (`llm/browser_bridge.py`, `hosted/bridge.py`): every prompt the pipeline already makes is handed to the visitor's open page, and the answer comes back. If the page closes, the run stops with a plain message.
- **The hybrid runner in the page** (`ui/src/renderer/src/hosted/hybrid.ts`, `schema.ts`, `bridgeLoop.ts`): Firebase AI Logic with Gemini Nano on the device first when the prompt fits, cloud Gemini otherwise, our own cloud retry when the device call fails, and a badge for where each answer ran.
- **AI Chat on the web** (`geminiBox.ts`, `mcpClient.ts`, `lib/chatTransport.ts`, `hosted/mcp_http.py`): cloud Gemini function calling over Clips Kitty's own MCP server, reached over HTTP.
- **App Check on every engine request** (`hosted/appcheck.py`), checked with Google's public keys, and signed per-visitor media links.
- **Speech to text with Gemini** (`transcription/browser.py`, `hosted/bridge.py`, `ui/src/renderer/src/hosted/hybrid.ts`): the video's sound goes to the page in parts, and cloud Gemini turns it into text through Firebase AI Logic. The server runs no AI model: in hosted mode every local model loader refuses to run (`core/local_models.py`).
- **The gaming layout picker on the web page** (`ui/src/renderer/src/hosted/LayoutStep.tsx`, `ui/src/renderer/src/components/GamingLayoutEditor.tsx`, `gaming/run.py`, `hosted/inputs.py`): the visitor places the facecam and game boxes on frames of their own video, and the render stacks them.
- **Visitor isolation, uploads, limits, 24-hour clean-up** (`hosted/`).
- **Posting straight to YouTube Shorts with YouTube's own API, on the owner's click** (`hosted/youtube.py`, `hosted/youtube_connect.py`, `deploy/youtube-connect.sh`, `hosted/guard.py`, `hosted/mcp_http.py`): AI Chat plans the post with the MCP tool `publish_plan`, and only the owner's click on the plan card uploads it with Google's YouTube Data API v3, through the desktop app's existing uploader (section 1). What is new is the web version around it: the owner's device sign-in on the server, the owner-only click, the limits and the plan card on the page.
- **The web page** (`ui/vite.hosted.config.mts`, `ui/src/renderer/hosted.html`, `ui/src/renderer/src/hosted/`), with the Clips Kitty Fire Kitty name, theme and mascot.
- **Hosting** (`firebase.json`, `deploy/`): Firebase Hosting for the page; the Lightsail setup script, Caddy for HTTPS, and the systemd unit with the engine's own system user.
- **Docs**: this page, [docs/HYBRID.md](HYBRID.md), [docs/HOSTED-SETUP.md](HOSTED-SETUP.md).

Posting straight to YouTube Shorts was built on Nov 29:

| Date | Commit | What |
|---|---|---|
| Nov 29 | b2867cf5 | The plan card posts straight to YouTube Shorts on the web page |
| Nov 29 | 31985fc4 | The engine side: the owner's device sign-in, the owner-only click, limits and plain words |
| Nov 29 | 2a40f3e7 | Merge of the two |
| Nov 29 | 7c91f93f | Fixes from the review: a network error is not an expired sign-in, visitors still see the plan card, the hourly cap counted up front, the private-lock wording updated |

The commit list for this part is added at the submission tag (`buildhybridai-2026`):

```
git log --reverse a79adcbc..buildhybridai-2026
```

Every AI step in the hosted version, speech to text included, is made by Gemini through Firebase AI Logic. The server runs no AI model and holds no model file: the facecam and game areas come from the boxes the visitor places, and FFmpeg cuts and renders.

Until Nov 28, the hosted server ran the desktop app's perception models (Whisper, YOLOv8, TalkNet, PANNs and RapidOCR among them). On Nov 28 they were replaced: speech to text moved to Gemini, the layout moved to the visitor's boxes, and those models were turned off in hosted mode.
