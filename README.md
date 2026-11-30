<div align="center">

<img src="docs/brand/clips-kitty-fire-kitty.png" alt="Clips Kitty Fire Kitty, a little red and orange fire cat" width="200">

# Clips Kitty Fire Kitty

**Your gameplay recordings into YouTube Shorts, in Chrome. The server runs no AI: your tab answers every AI step with Gemini Nano on your computer when the prompt fits, and with cloud Gemini when it doesn't.**

For small creators who post their gameplay on YouTube: no install, no account, 0 usage fees. The web version of [Clips Kitty](https://github.com/ColinGPT9/clips-studio), the open-source desktop app with about 29,000 downloads.

**Try it in Chrome: [clips-kitty-fire-kitty.web.app](https://clips-kitty-fire-kitty.web.app)** · Built for #BuildHybridAI 2026

</div>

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

- **Where Firebase AI Logic is called.** [`ui/src/renderer/src/hosted/firebase.ts`](ui/src/renderer/src/hosted/firebase.ts) imports `getAI` from `firebase/ai` (line 12) and starts App Check (reCAPTCHA Enterprise) and `getAI(app, { backend: new GoogleAIBackend() })` (lines 108-112). [`hybrid.ts`](ui/src/renderer/src/hosted/hybrid.ts) makes the `PREFER_ON_DEVICE` (Gemini Nano) and `ONLY_IN_CLOUD` models (lines 483-494) and calls `generateContent` for every engine prompt (lines 298, 361 and 363; `runPrompt`, called from [`bridgeLoop.ts`](ui/src/renderer/src/hosted/bridgeLoop.ts) lines 136 and 177). [`geminiBox.ts`](ui/src/renderer/src/hosted/geminiBox.ts) runs AI Chat's cloud function calling (lines 216-300 and 328-338). The server runs no model: [`llm/browser_bridge.py`](llm/browser_bridge.py) hands each prompt the pipeline makes to the visitor's page, `deploy/hosted-settings.yaml` sets `model: browser/gemini`, and in this web version the engine refuses to load any local model ([core/local_models.py](core/local_models.py)). The other model backends under `llm/` (Ollama, OpenRouter, ChatGPT sign-in) belong to the desktop app and are never reached here.
- **New since Nov 11:** [docs/BUILT-NOV-11-30.md](docs/BUILT-NOV-11-30.md). **Host your own:** [docs/HOSTED-SETUP.md](docs/HOSTED-SETUP.md).
- **Licence and source.** AGPL-3.0, like Clips Kitty ([LICENSE](LICENSE), [NOTICE](NOTICE)). The page links to the exact version it runs.

---

## Clips Kitty, the app this is made with

Clips Kitty Fire Kitty is the web version of [Clips Kitty](https://github.com/ColinGPT9/clips-studio), an open-source (AGPL-3.0) Windows app that turns long videos into captioned vertical Shorts on the creator's own PC. This repository carries the whole Clips Kitty engine because the web version runs on it; the desktop app's guide and downloads are in its own repository. What was built for #BuildHybridAI between Nov 11 and Nov 30 is in [docs/BUILT-NOV-11-30.md](docs/BUILT-NOV-11-30.md).

## Licence

AGPL-3.0 ([LICENSE](LICENSE)); third-party parts and their licences are in [NOTICE](NOTICE).
