# How Clips Kitty Fire Kitty works

**Clips Kitty Fire Kitty turns a long video into Shorts with Gemini, on your own computer when it can.**

Clips Kitty Fire Kitty is the web version of [Clips Kitty](https://github.com/ColinGPT9/clips-studio), an existing open-source desktop app for Windows, built for #BuildHybridAI 2026. It uses Gemini through the Firebase AI Logic hybrid inference SDK: Gemini Nano on your device in Chrome when it can, cloud Gemini otherwise. Clips Kitty Fire Kitty is not made or endorsed by Google or Firebase. This page is for judges and developers.

## How AI is used

Every AI step in Clips Kitty Fire Kitty is made by Gemini through Firebase AI Logic, called from the page with the Firebase JS SDK. Turning the speech into text, choosing the best moments, ranking them, writing titles and hashtags, reading what you ask for and driving the app from the AI Chat panel are all Gemini prompts. Each one runs on your device with Gemini Nano in Chrome when it fits (`PREFER_ON_DEVICE`), and in the cloud when it is too long, when your computer can't run Nano, or when the device call fails, in which case our code retries it in the cloud. The AI Chat panel uses cloud Gemini function calling over Clips Kitty's own MCP server. Each answer shows where it ran.

**Speech to text is always cloud Gemini.** The engine cuts the video's sound into parts of about a minute and hands each part to your page as an audio prompt, with a JSON schema for the phrases and their times. Your page sends it to cloud Gemini through Firebase AI Logic. Its row in "What Gemini did" says Cloud, with the reason: "Speech goes to cloud Gemini: Firebase AI Logic sends only text and pictures to Gemini Nano." Gemini gives a start and end time for each phrase; the engine spreads that time over the phrase's words for the caption highlight, so word times are estimated, not measured.

## What the server does

The server runs no AI model and holds no model file. Every AI step, speech to text included, is a Gemini prompt through Firebase AI Logic. The facecam and game areas come from the boxes you place in the layout picker, not from a detector. When the pipeline needs an answer, it hands the prompt to your open page, and your page asks Gemini. If you close the page, the run stops and says so.

What the server does instead:

| Part | What it does |
|---|---|
| FFmpeg | cuts the parts of sound for speech to text, finds silent parts (so they are not sent), renders the Shorts from your boxes, and makes the still frames |
| The queue and the prompt bridge | one run at a time; each prompt waits for your page to answer it |
| Plain measurements (no model) | loudness and motion curves, and the panel edges inside your game box |
| The MCP server | the tools AI Chat calls, over HTTP |
| App Check | checks the token on every request with Google's public keys |

In hosted mode, a guard (`core/local_models.py`) refuses every local model loader, and the setup installs none of the model packages and fetches no weights.

## The flow, in order

```
 Your Chrome tab (Firebase Hosting)                    The engine (AWS Lightsail)
 ----------------------------------                    --------------------------
 1. App Check token (reCAPTCHA Enterprise)  ------->   checks it with Google's public keys
 2. upload an MP4, place the boxes          ------->   queues a run (one at a time)
 3. waits for a prompt (long-poll)          <-------   "Transcribing speech": a part of the
                                                       sound + JSON schema, one per minute
    cloud Gemini (Firebase AI Logic)
    turns it into phrases with times        ------->   the transcript is saved
 4. waits for a prompt                      <-------   "Picking clips": the prompt and its JSON schema
 5. Firebase AI Logic runs it:
    Gemini Nano on the device if it fits,
    else cloud Gemini (and badges it)
 6. sends the answer back                   ------->   the pipeline goes on as on the desktop
    ...the same for ranking, titles, your focus words...
 7. plays and downloads the clips           <-------   FFmpeg renders them from your boxes (signed links)
 8. AI Chat: cloud Gemini function calling  <------>   /mcp: Clips Kitty's own MCP tools
```

## The page

- **Firebase AI Logic, hybrid** (`ui/src/renderer/src/hosted/hybrid.ts`). Two model instances: one `PREFER_ON_DEVICE`, one `ONLY_IN_CLOUD`. A prompt goes to the device only if Chrome's `LanguageModel` says `available` and the prompt, its schema and the answer fit the device budget (Remote Config `device_token_budget`, 8000 tokens by default, under Nano's limit). Otherwise it goes to the cloud with a reason: too long, device unavailable, or no device API.
- **Our own fallback.** `PREFER_ON_DEVICE` only falls back to the cloud when the device model is unavailable, not when the device call itself fails. So the page catches a device failure and retries in the cloud, races a slow device against the cloud after `device_race_s` (120 s), and retries in the cloud when the device returns JSON that does not parse.
- **Schemas on both sides.** On the device the schema goes in as `responseConstraint`; in the cloud as `responseSchema` (converted in `schema.ts`).
- **Badges.** Each answer's `inferenceSource` (`on_device` or `in_cloud`) is shown in the activity list with the reason and the time, and counted for the visit.
- **Gemini Nano download.** If Chrome says the model is `downloadable`, the page shows a "Download Gemini Nano" button with a progress bar. While it downloads, prompts go to the cloud, so nothing waits.
- **App Check** (`firebase.ts`): reCAPTCHA Enterprise, score-based. Every request to the engine carries the App Check token.
- **Remote Config** holds only four values: the cloud model, the AI Chat model, and the two device numbers above.
- **AI Chat** is the same docked panel as the desktop app. In Clips Kitty Fire Kitty its loop runs in the page (`geminiBox.ts`): cloud Gemini function calling, with the tools listed by the engine's MCP server over HTTP (`mcpClient.ts`, `@modelcontextprotocol/client`). Tools never go to the device: function calling is cloud only.

## The engine

The engine is the desktop app's Python engine with one switch, `CLIPS_KITTY_HOSTED=1`. Without it nothing changes. With it, `hosted/` adds:

- **One new LLM provider, `browser/gemini`** (`llm/browser_bridge.py`). The pipeline already talks to every model through one interface, so it hands each prompt to this provider, which puts it in the visitor's queue (`hosted/bridge.py`) and waits for the page's answer. Every existing prompt is kept as it was.
- **Speech to text through the bridge** (`transcription/browser.py`, the `browser` transcription backend). It sends the sound in parts to the page as audio prompts and builds the transcript from Gemini's phrases. The few pipeline changes for the web version (this backend, and the layout boxes reaching the render) sit behind the hosted switch.
- **No local AI model** (`core/local_models.py`). In hosted mode every local model loader refuses to run, so a run can never fall back to one.
- **Your layout reaches the render.** The boxes you place in the page's gaming layout picker go with the run, and FFmpeg stacks the facecam and the gameplay from them. A run with no boxes uses the whole game with a blurred background; the sample has its own saved layout.
- **App Check on every request**, checked with Google's public keys (no service account, no secret). Clip playback uses a signed per-visitor link instead, because a `<video>` tag can't send headers.
- **Visitors see only their own work**, which is deleted after 24 hours. An allow-list of routes; anything else is "Not part of the web demo."
- **Uploads only (up to 10 minutes), plus a ready-made sample.** Gaming videos only: every run uses the gaming layout.
- **Limits:** one run at a time per visitor, a small queue, 30 AI Chat actions an hour (each tool AI Chat uses counts once, and one message often uses 2 to 4).
- **Posting straight to YouTube Shorts with YouTube's own API, only after the owner's click.** AI Chat's cloud Gemini plans the post with the MCP tool `publish_plan`; the page shows the plan card. A visitor can see a plan but can never post. The owner unlocks posting with a passphrase; the card's button then uploads each clip, public, with Google's YouTube Data API v3 (`publish/youtube_shorts.py`), and the privacy YouTube applied is read back and shown. The model can never upload: `publish_plan_execute` is never offered to it, and the upload route takes only the owner's token. The owner's YouTube sign-in is made once on the server with Google's device sign-in (`deploy/youtube-connect.sh`) and stays there, readable by the engine only. Owner uploads are capped at 10 an hour, under Google's 100 a day.
- **No HyperFrames animations on the web page.** The page offers no animation tools and the guard has no animation routes; the animations stay in the Clips Kitty desktop app. The server setup (`deploy/setup-lightsail.sh`) does not install HyperFrames or Node. The engine runs as its own system user, `ckengine`, which can read the code but not change it, and has no sudo rights.

## Every LLM call the pipeline makes

All of them go through the bridge, so all are Gemini through Firebase AI Logic. Checked on this branch with:
`grep -rnE "\.(generate|look|chat)\(|generate_json\(" --include=*.py . | grep -v "^./tests\|^./examples\|^./llm/"`

| File:line | What | In Clips Kitty Fire Kitty? |
|---|---|---|
| analysis/highlights.py:459, :465 | clip picking (JSON with a schema) | yes, the main call |
| analysis/fusion.py:1078 | ranking fused clips | yes, on every run with two or more clips |
| analysis/intent.py:366 | reading your focus words | yes, when you give a focus |
| analysis/metadata.py:72, :127 | titles, descriptions and hashtags | yes |
| video/hyperframes.py:506-507 | writing an animation (an HTML document) | no (animations are not offered on the web page) |
| analysis/clip_edit.py:55 | AI edit of one clip | no (route not offered) |
| creator/extractor.py:77, :86 | creator learning | no (off in the hosted settings) |
| multilingual/translate.py:63, multilingual/metadata.py:39 | translation | no (off) |
| server/text_updates.py:69, :195 | live text updates | no (not in the web build) |
| analysis/game_vision.py:64, :165, sports/basketball/look.py:98 | looking at frames | no (the provider does not take images) |
| server/agent.py:366 | the desktop AI Chat loop | no: in Clips Kitty Fire Kitty that loop runs in the page |
| server/ai_api.py:441 | a sign-in test | no (route not offered) |

## Privacy

- Your video, its transcript and its clips stay on the engine and are deleted after 24 hours.
- A prompt holds parts of the transcript, or for speech to text a part of the video's sound. It goes only to your own page and, from there, to Gemini through Firebase AI Logic (on your device when it runs there; speech to text always in the cloud).
- The engine logs only each prompt's purpose, length, where it ran and how long it took, never the prompt, the sound or the answer.

## Run it yourself

- The steps to host your own copy are in [docs/HOSTED-SETUP.md](HOSTED-SETUP.md): a Firebase project (free Spark plan), an Ubuntu 24.04 server, `deploy/setup-lightsail.sh`.
- The page: `npm --prefix ui run build:hosted` builds `ui/dist-hosted`. Its Firebase config comes from `ui/.env.hosted.local` (see `ui/.env.hosted.example`), which git ignores.
- To try the page on your own PC before a Firebase project exists, a dev build with `VITE_FAKE_AI=1` answers from canned rules. The production build refuses to build with it set.

## What existed and what is new

Clips Kitty is an existing open-source desktop app. Built between Nov 11 and Nov 30: the web version, the Gemini-in-your-browser provider, speech to text with Gemini, the gaming layout picker on the web page, the hybrid on-device and cloud runner, the MCP server over HTTP, the AI Chat panel, HyperFrames animations (in the desktop app; the web page does not offer them) and the hosted setup. [docs/BUILT-NOV-11-30.md](BUILT-NOV-11-30.md) lists every change.

## Licence

AGPL-3.0, like Clips Kitty. The page's footer links to the source at the exact version that is running. New dependencies and their licences are listed in [NOTICE](../NOTICE).
