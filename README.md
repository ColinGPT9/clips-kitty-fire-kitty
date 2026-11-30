<div align="center">

<img src="docs/brand/clips-kitty-fire-kitty.png" alt="Clips Kitty Fire Kitty, a little red and orange fire cat" width="200">

# Clips Kitty Fire Kitty

**Your gameplay recordings into YouTube Shorts, in Chrome. The server runs no AI: your tab answers every AI step with Gemini Nano on your computer when the prompt fits, and with cloud Gemini when it doesn't.**

For small creators who post their gameplay on YouTube, with no editing team and no subscription: no install, no account, 0 usage fees and no credits that run out. By the creator of [Clips Kitty](https://github.com/ColinGPT9/clips-studio), the open-source desktop app with about 29,000 downloads; this is its web version.

**Try it in Chrome: [clips-kitty-fire-kitty.web.app](https://clips-kitty-fire-kitty.web.app)** · **[Watch the demo video (3 min)](https://youtu.be/PQGluNjynDI)** · Built for #BuildHybridAI 2026

</div>

### See it work

<p align="center"><a href="https://youtu.be/PQGluNjynDI"><img src="docs/media/demo-video.gif" alt="The opening of the demo video: a vertical Short made from a gameplay recording plays beside the What Gemini did list, where most rows say On your device and a few say Cloud. An orange badge says Watch the demo video (2:53)." width="760"></a></p>

Click the GIF to watch the demo video on YouTube (2:53).

<p align="center"><img src="docs/media/ai-chat-make-shorts.gif" alt="In the AI Chat panel someone types &quot;Clip this video, the robberies&quot;, attaches an MP4 with the paperclip and sends it. The layout picker opens on a gameplay frame, the Webcam box goes on the facecam and the Game box round the gameplay, and Use this layout is clicked. AI Chat then shows the upload reaching 100% and says the run started." width="760"></p>

Ask AI Chat to clip your gameplay recording, attach the MP4 with the paperclip, place the Webcam and Game boxes, and the run starts when the upload finishes (waits sped up).

<p align="center"><img src="docs/media/what-gemini-did.gif" alt="Sped-up recording of the Your run card. Under What Gemini did, nine Transcribing speech rows are marked Cloud, with the note that Firebase AI Logic sends only text and pictures to Gemini Nano. Then Reading your request, Picking clips, Ranking clips and Writing titles rows appear, most marked On your device and three marked Cloud with the note that the device was slow, so the cloud answered first." width="760"></p>

A real run, sped up: speech goes to cloud Gemini, most text steps run on your device with Gemini Nano, and when the device was slow the cloud answered first, with the reason on each row.

<p align="center"><img src="docs/media/post-to-youtube-shorts.gif" alt="In AI Chat someone types &quot;Post the clip Taking the Loot Fast to YouTube Shorts now&quot;. The reply lists the MCP tool calls list_videos, list_clips and publish_plan, a plan card says nothing has been posted yet, the owner clicks Post to YouTube Shorts, and a row appears with the clip on YouTube Shorts, public, and its youtube.com/shorts link." width="760"></p>

AI Chat plans the post through Clips Kitty's MCP tools, and only the owner's click uploads it to YouTube Shorts with the YouTube Data API (waits sped up).

<p align="center"><img src="docs/media/visitor-button-off.gif" alt="A visitor asks AI Chat to post the clip to YouTube Shorts and gets the same plan card, with the Post to YouTube Shorts button turned off and the line: Posting is on only for the app's owner in this demo." width="620"></p>

A visitor gets the same plan card with the button turned off: only the app's owner can post from this demo.

<p align="center"><img src="docs/media/short-on-youtube.gif" alt="The posted Short, Taking the Loot Fast, playing on YouTube Shorts on the Clips Kitty channel, with the facecam on top, the gameplay below and its captions burned in." width="420"></p>

The posted Short, live on YouTube.

<sub>The gameplay in these GIFs is CC BY 3.0 footage, trimmed and reframed; its creator is credited by name on the live page and in the demo video's description.</sub>

### Try it in 5 minutes

1. Click **Open the finished example** to see Shorts the page made from the sample gameplay recording.
2. If the **Gemini on this computer** panel shows **Download Gemini Nano**, click it first; until Nano is ready every row says **Cloud**, with the reason. Type `the robberies` in **What should the clips be about?**, click **Try a sample gameplay recording** and keep the tab open. Within a few minutes, **What Gemini did** shows rows for reading your request and picking clips: **On your device** when Chrome's Gemini Nano is ready, or **Cloud** with the reason. If someone else's run is going, yours waits in line and the page shows your place. A whole run takes about 30 minutes, most of it FFmpeg work on the small demo server.
3. In the **AI Chat** panel (if it is closed, click **AI Chat** at the top of the page), try `Post my best Short to YouTube Shorts`: Gemini plans the post with Clips Kitty's MCP tools, and only the owner's click posts it (for visitors the **Post to YouTube Shorts** button stays off), straight to YouTube Shorts with YouTube's own API ([the real posted Short](https://www.youtube.com/shorts/NuNOtS_pGLA)).

### How it uses Firebase AI Logic, feature by feature

| Feature | Inference mode | Why |
|---|---|---|
| Reading your request, picking clips, ranking them, titles and hashtags | `PREFER_ON_DEVICE`: Gemini Nano, with cloud Gemini as the fallback | Text prompts with a JSON schema that fit Nano's budget (Remote Config `device_token_budget`, 8000 tokens by default), so the answer costs nothing and spends no cloud quota. The cloud answers when a prompt is too long, Nano isn't ready, the device fails or returns bad JSON, or it takes longer than `device_race_s` |
| Speech to text | `ONLY_IN_CLOUD` | Firebase AI Logic gives Gemini Nano text and pictures, not sound |
| AI Chat: function calling over Clips Kitty's MCP server | `ONLY_IN_CLOUD` | Function calling is cloud only |

Each answer shows **On your device** or **Cloud**, and why when it went to the cloud; in the recorded run 8 of the 11 text prompts ran on Gemini Nano. App Check (reCAPTCHA Enterprise) guards every AI call and every engine request (clip playback uses a signed per-visitor link), Remote Config holds the model names and device limits, and the server holds no AI model. How it works: [docs/HYBRID.md](docs/HYBRID.md).

<p align="center"><img src="docs/media/hybrid-diagram.png" alt="Diagram: the visitor's Chrome tab, on Firebase Hosting, runs every AI step through Firebase AI Logic: Gemini Nano on the device for the request, picking, ranking and titles, or cloud Gemini when Nano can't (speech, AI Chat's tools, big or slow prompts), with App Check guarding every request. The Clips Kitty engine on the server sends each prompt or piece of audio to the tab and gets the answer back; it runs FFmpeg, the MCP server and the YouTube Data API upload on the owner's click, and holds no AI model." width="760"></p>

- **Where Firebase AI Logic is called.** [`ui/src/renderer/src/hosted/firebase.ts`](ui/src/renderer/src/hosted/firebase.ts) imports `getAI` from `firebase/ai` (line 12) and starts App Check (reCAPTCHA Enterprise) and `getAI(app, { backend: new GoogleAIBackend() })` (lines 108-112). [`hybrid.ts`](ui/src/renderer/src/hosted/hybrid.ts) makes the `PREFER_ON_DEVICE` (Gemini Nano) and `ONLY_IN_CLOUD` models (lines 483-494) and calls `generateContent` for every engine prompt (lines 298, 361 and 363; `runPrompt`, called from [`bridgeLoop.ts`](ui/src/renderer/src/hosted/bridgeLoop.ts) lines 136 and 177). [`geminiBox.ts`](ui/src/renderer/src/hosted/geminiBox.ts) runs AI Chat's cloud function calling (lines 216-300 and 328-338). The server runs no model: [`llm/browser_bridge.py`](llm/browser_bridge.py) hands each prompt the pipeline makes to the visitor's page, `deploy/hosted-settings.yaml` sets `model: browser/gemini`, and in this web version the engine refuses to load any local model ([core/local_models.py](core/local_models.py)). The other model backends under `llm/` (Ollama, OpenRouter, ChatGPT sign-in) belong to the desktop app and are never reached here.
- **What it costs.** 0 usage fees and no credits that run out: the only cost is your own hosting, because everyone hosts their own copy ([docs/HOSTED-SETUP.md](docs/HOSTED-SETUP.md)). Firebase Hosting serves the page at no cost on the free Spark plan. The engine runs no AI model and needs no graphics card, so one small server is enough (2 shared CPU cores and 4 GB of memory; on Google Cloud that is a Compute Engine e2-medium at about $24.50 a month on demand), and that doesn't run out like credits. Cloud Gemini (speech and AI Chat) runs on Firebase AI Logic's no-cost tier within its daily limits; heavier use moves to pay as you go. The public link is a demo for judging, with fair-use limits.
- **New since Nov 11:** [docs/BUILT-NOV-11-30.md](docs/BUILT-NOV-11-30.md). **Host your own:** [docs/HOSTED-SETUP.md](docs/HOSTED-SETUP.md).
- **Licence and source.** AGPL-3.0, like Clips Kitty ([LICENSE](LICENSE), [NOTICE](NOTICE)). The page links to the exact version it runs.

---

## Clips Kitty, the app this is made with

Clips Kitty Fire Kitty is the web version of [Clips Kitty](https://github.com/ColinGPT9/clips-studio), an open-source (AGPL-3.0) Windows app that turns long videos into captioned vertical Shorts on the creator's own PC. This repository carries the whole Clips Kitty engine because the web version runs on it; the desktop app's guide and downloads are in its own repository. What was built for #BuildHybridAI between Nov 11 and Nov 30 is in [docs/BUILT-NOV-11-30.md](docs/BUILT-NOV-11-30.md).

## Licence

AGPL-3.0 ([LICENSE](LICENSE)); third-party parts and their licences are in [NOTICE](NOTICE).
