# What was built between Nov 11 and Nov 30, 2026

Clips Kitty Fire Kitty is built on Clips Kitty, an existing open-source desktop app. The #BuildHybridAI rules allow an existing app if it is significantly updated and the entry says what was built in the submission window. This page says exactly that, from the git history.

PR numbers link to pull requests in [ColinGPT9/clips-studio](https://github.com/ColinGPT9/clips-studio), where the work is reviewed. Clips Kitty Fire Kitty's repo is pushed from the branch these commits were made on, so it carries the same history and every commit id below is in it too. Those ids differ from the same commits on Clips Kitty's pull request branches, because this repo's author lines use the GitHub noreply address. (If a pull request is later squash-merged into Clips Kitty, its commit there gets a new id; the ids here stay the ones in Clips Kitty Fire Kitty's history.) Commits that only raise the README's star goal or add a README badge are left out.

## 1. Before Nov 11: the existing app

Clips Kitty 2.1.0, a Windows desktop app: the pipeline (Whisper transcription, the clip-picking prompts, YOLOv8 and TalkNet framing, PANNs game sounds, RapidOCR game text, captions, gaming split layouts, sports modes), the local engine API, the MCP server over stdio, and posting to social media through a scheduling service.

**The cut-off commit** is the last commit on the branch dated before Nov 11, 2026, 00:00 Eastern time:

```
git log -1 --before=2026-11-11T00:00 HEAD
2ea80d31  2026-11-05  fix(i18n): translate UI attributes across components (#217)
```

781 commits lead up to it. (The next commit, 8990e4ae "Update GitHub star goal to 250", was made at 00:00:31 on Nov 11 and is a star-goal commit, so it is left out below.)

## 2. Built Nov 11 to 30 in Clips Kitty (then carried into Clips Kitty Fire Kitty)

From `git log --reverse 2ea80d31..HEAD`, star-goal and badge commits left out.

### The text box and HyperFrames (the two pieces Clips Kitty Fire Kitty builds on)

| Date | Commit | What | PR |
|---|---|---|---|
| Nov 22 | bd763992 | MCP: `start_queue` and `clip_posts` tools for AI agents | [#288](https://github.com/ColinGPT9/clips-studio/pull/288) |
| Nov 25 | 6305bb66 | The text box (Ask Clips Kitty) drives the MCP tools: its own model picker, posting only on a click, `set_clip_text` | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 3c8a3a47 | Check the box's key with the catalog's provider id (CodeQL) | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 4614c070 | The box on the Clip Editor page too, one conversation, plain replies | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 61fc8ca9 | Fixes from the box's app test | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | f2595d90 | The box becomes one docked panel (AI Chat) with three model dropdowns | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 25 | 9590a042 | Animations on clips with HyperFrames, as published (`add_animation`) | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | 6a2eaddd | HyperFrames: check a block's words, a working start for written animations | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | 395b642a | Update the box test's stand-in for the page context argument | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 25 | 98498eaa, 3a5bb246, d37f42cb, 461c969b | Merges of the text box branch into the HyperFrames branch | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 26 | 91e77998 | Check weekly for new HyperFrames versions | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 26 | 12f74a81 | Run the HyperFrames check on pull requests that change its pins | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 27 | 4ba2267b | AI Chat: the click-through fixes from the editor build | [#304](https://github.com/ColinGPT9/clips-studio/pull/304) |
| Nov 27 | 84eadac7 | Merge of the text box branch into the HyperFrames branch | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |
| Nov 27 | c0eed694 | AI Chat: a HyperFrames Try example | [#305](https://github.com/ColinGPT9/clips-studio/pull/305) |

The hosted page (Clips Kitty Fire Kitty) does not offer the HyperFrames animations; they stay in the desktop app.

### Fixes and other changes to the app

| Date | Commit | What | PR |
|---|---|---|---|
| Nov 14 | 396b7168 | Drop the alpha wording: Clips Kitty is a stable release | [#241](https://github.com/ColinGPT9/clips-studio/pull/241) |
| Nov 17 | 29fdbd93 | A GTA 6 stream clipping guide on the gaming page | [#252](https://github.com/ColinGPT9/clips-studio/pull/252) |
| Nov 20 | 6a17ad3a | Keep every chosen setting for a video added with Upload video file | [#274](https://github.com/ColinGPT9/clips-studio/pull/274) |
| Nov 20 | f65f29b0 | Turn the end card off by default | [#275](https://github.com/ColinGPT9/clips-studio/pull/275) |
| Nov 20 | eeba3f89 | Bundle the GTA 6 plugin's 0.5.3 listing | [#276](https://github.com/ColinGPT9/clips-studio/pull/276) |
| Nov 20 | 22beb008 | Let the catalog list apps built from Clips Kitty's own code | [#277](https://github.com/ColinGPT9/clips-studio/pull/277) |
| Nov 20 | 868c073e | Pin every GitHub Action to a commit | [#278](https://github.com/ColinGPT9/clips-studio/pull/278) |
| Nov 22 | 92ce3210 | Make clips with FFmpeg 9, and fail a run whose clips all fail | [#286](https://github.com/ColinGPT9/clips-studio/pull/286) |

### README pictures (direct commits, no pull request)

| Date | Commit | What |
|---|---|---|
| Nov 17 | 54812471 | Show the GTA 6 reaction clipping demo above basketball |
| Nov 17 | f6470f30 | Clips Kitty branding on the gaming stream GIF |
| Nov 17 | 4cb52c92 | Show the gaming layout picker in the README |
| Nov 17 | 51afd4c4 | Center the webcam in the gaming layout screenshot |
| Nov 17 | 9dfda64c | Link the gaming demo GIF to the setup guide |
| Nov 17 | b432efdd | Make the GIF's setup guide button easier to see |
| Nov 17 | 7047e42d | Reduce the size of the setup guide button |

## 3. Built Nov 11 to 30 in Clips Kitty Fire Kitty only

Everything below is new in this repo and sits behind the hosted switch (`CLIPS_KITTY_HOSTED=1` for the engine, the hosted build for the page). The desktop app is unchanged. How it works is in [docs/HYBRID.md](HYBRID.md).

- **"Gemini in your browser", the one new LLM provider** (`llm/browser_bridge.py`, `hosted/bridge.py`): every prompt the pipeline already makes is handed to the visitor's open page, and the answer comes back. If the page closes, the run stops with a plain message.
- **The hybrid runner in the page** (`ui/src/renderer/src/hosted/hybrid.ts`, `schema.ts`, `bridgeLoop.ts`): Firebase AI Logic with Gemini Nano on the device first when the prompt fits, cloud Gemini otherwise, our own cloud retry when the device call fails, and a badge for where each answer ran.
- **AI Chat on the web** (`geminiBox.ts`, `mcpClient.ts`, `lib/chatTransport.ts`, `hosted/mcp_http.py`): cloud Gemini function calling over Clips Kitty's own MCP server, reached over HTTP.
- **App Check on every engine request** (`hosted/appcheck.py`), checked with Google's public keys, and signed per-visitor media links.
- **Speech to text with Gemini** (`transcription/browser.py`, `hosted/bridge.py`, `ui/src/renderer/src/hosted/hybrid.ts`): the video's sound goes to the page in parts, and cloud Gemini turns it into text through Firebase AI Logic. The server runs no AI model: in hosted mode every local model loader refuses to run (`core/local_models.py`).
- **The gaming layout picker on the web page** (`ui/src/renderer/src/hosted/LayoutStep.tsx`, `ui/src/renderer/src/components/GamingLayoutEditor.tsx`, `gaming/run.py`, `hosted/inputs.py`): the visitor places the facecam and game boxes on frames of their own video, and the render stacks them.
- **Visitor isolation, uploads, limits, 24-hour clean-up, owner-only posting** (`hosted/`).
- **The web page** (`ui/vite.hosted.config.mts`, `ui/src/renderer/hosted.html`, `ui/src/renderer/src/hosted/`), with the Clips Kitty Fire Kitty name, theme and mascot.
- **Hosting** (`firebase.json`, `deploy/`): Firebase Hosting for the page; the Lightsail setup script, Caddy for HTTPS, and the systemd unit with the engine's own system user.
- **Docs**: this page, [docs/HYBRID.md](HYBRID.md), [docs/HOSTED-SETUP.md](HOSTED-SETUP.md).

The commit list for this part is added at the submission tag (`buildhybridai-2026`):

```
git log --reverse c0eed694..buildhybridai-2026
```

Every AI step in the hosted version, speech to text included, is made by Gemini through Firebase AI Logic. The server runs no AI model and holds no model file: the facecam and game areas come from the boxes the visitor places, and FFmpeg cuts and renders.

Until Nov 28, the hosted server ran the desktop app's perception models (Whisper, YOLOv8, TalkNet, PANNs and RapidOCR among them). On Nov 28 they were replaced: speech to text moved to Gemini, the layout moved to the visitor's boxes, and those models were turned off in hosted mode.
