# Clips Kitty Fire Kitty: setting up the hosted version

Clips Kitty Fire Kitty is the web version of Clips Kitty, built for #BuildHybridAI. The page lives on Firebase Hosting and the engine on an AWS Lightsail server. This page lists the steps only the owner can do (console clicks and two commands), in order, and then how to take it all down after judging.

These steps were written for the owner, who built and deployed Clips Kitty Fire Kitty with AI coding agents: where a step says "the agent", it means the coding agent that ran the builds and the deploy. If you host your own copy, run those parts yourself; every command is on this page.

About 70 minutes in all. Nothing here is secret except the owner passphrase in step 7 and the YouTube client secret in step 7b, and those are only ever typed on the server.

Posting goes straight to YouTube Shorts through YouTube's own API (Google's YouTube Data API v3). Only the owner's click on AI Chat's plan card posts.

Keep a note open and write down, as you go:
- the **project ID** (it may be `clips-kitty-fire-kitty`, or something like `clips-kitty-fire-kitty-1a2b3` if that is taken);
- the **project number**;
- the **App ID**;
- the **reCAPTCHA site key**;
- the server's **static IP**.

None of these are secret. Where a step says `<project-id>`, use your real project ID.

## Before the builders can test with Gemini

### 1. Make the Firebase project (5 minutes)
1. Go to console.firebase.google.com and click **Add project** (or **Create a project**).
2. Name it `clips-kitty-fire-kitty`. If Firebase says that ID is taken, take the one it suggests.
3. Turn **Google Analytics off** and click **Create**.
4. It stays on the free **Spark** plan. Do not upgrade.
5. Click the gear icon (top left) > **Project settings**. Write down the **Project ID** and the **Project number**.

### 2. Turn on AI Logic (5 minutes)
1. In the left menu: **Build > AI Logic** (it may be under "AI").
2. Click **Get started** and pick **Gemini Developer API** (the free one). Accept the prompts.

### 3. Add the web app (5 minutes)
1. Gear icon > **Project settings** > scroll to **Your apps** > click the **Web** icon (`</>`).
2. Nickname: `web`. Do not tick Firebase Hosting here. Click **Register**.
3. Copy the whole config block it shows (apiKey, authDomain, projectId, appId and so on) into your note. Write down the **App ID**.
4. This config is not secret. It is only kept out of the GitHub repo: it goes in `ui/.env.hosted.local` on your PC, which git ignores.

### 4a. Set up App Check (10 minutes)
1. Open console.cloud.google.com and pick the `clips-kitty-fire-kitty` project at the top.
2. Search for **reCAPTCHA** (it may be under Security, called Fraud Defense). Click **Create key**.
3. Type: **Website**. Choose the **score-based** kind (no checkbox).
4. Domains: add `<project-id>.web.app` and `<project-id>.firebaseapp.com`. Do **not** add localhost.
5. Create it and copy the **site key** into your note.
6. Back in the Firebase console: **Build > App Check** (or Security > App Check) > **Apps** > your `web` app > **reCAPTCHA Enterprise** > paste the site key > **Save**.
7. Do **not** press any **Enforce** button yet. That is step 4b.

### 8. Sign the Firebase tool in on your PC (3 minutes)
1. Open PowerShell and type: `npx firebase-tools login`
2. A browser opens. Sign in with the same Google account and allow it.
3. After this, the agents can put the page online, but only when you say go.

When these are done, paste your note (project ID, project number, App ID, the config block, the site key) to the agent.

## When a builder asks

### 5. Make the Lightsail server (10 minutes)
1. First check money: AWS console > **Billing** > **Credits**. See whether your credits cover Lightsail. If not, it costs about $14 until judging ends on Dec 16. Check the price on the Lightsail page on the day.
2. Go to lightsail.aws.amazon.com > **Create instance**.
3. Pick **Linux/Unix** > **OS only** > **Ubuntu 24.04**.
4. Pick the **$24 a month** plan (4 GB memory, 2 vCPUs). The server runs no AI model, so this is enough: every AI step runs in Gemini through Firebase AI Logic. Its CPU is burstable, so leave some time between the dry run and the recording. Name it `clips-kitty-fire-kitty`. Click **Create**.
5. Open the new server > **Networking** tab:
   - **Create static IP** and attach it to this server. Write down the IP.
   - Under **IPv4 Firewall**: **Add rule** > HTTPS (443) > Save.
   - Under **IPv6 Firewall**: **Add rule** > HTTPS (443) > Save.

### 9. Make the empty GitHub repo (2 minutes)
1. Go to github.com/new.
2. Name: `clips-kitty-fire-kitty`. **Public**. No README, no .gitignore, licence **None** (the code already carries its AGPL-3.0 licence).
3. Description (it starts with "Clips Kitty" so search engines and AI assistants tie it to Clips Kitty), paste:
   `Clips Kitty Fire Kitty: the web version of Clips Kitty, the free, open-source app that turns long videos into Shorts. Gemini on your own computer when it can, through Firebase AI Logic. Built for #BuildHybridAI.`
4. Click **Create**.
5. Before the push, switch GitHub Actions off: on the new repo, **Settings > Actions > General > Actions permissions > Disable actions > Save**. The repo is a copy of Clips Kitty, so it carries Clips Kitty's workflows; with Actions on, the push itself would start them, and one of them commits to the repo every day. Clips Kitty Fire Kitty needs none of them, so leave Actions off through judging.
6. Tell the agent "go for the push". The push does not wait for the text box (#304) or HyperFrames (#305) to be merged into the main app: the new repo carries their code either way, and merging them stays your call.
7. After the push: on the repo page, the gear next to **About** > **Topics**, paste:
   `clips-kitty youtube-shorts short-form-video video-clipping ai-video-editor gemini gemini-nano firebase firebase-ai-logic hybrid-ai on-device-ai chrome-built-in-ai mcp buildhybridai`
   and set **Website** to the page's address (`https://<project-id>.web.app`).

### 6. Run the setup on the server (2 minutes of typing, then a few minutes of waiting)
It downloads no AI models. It also adds a 2 GB swap file, and stops if it finds any model file on the server.
Only after the push in step 9.
1. In Lightsail, open the server and click **Connect using SSH** (a browser window with a black screen).
2. The agent gives you one line to paste. It looks like this, with your IP written with dashes (for example `3-91-20-7`):

   ```
   git clone https://github.com/ColinGPT9/clips-kitty-fire-kitty && cd clips-kitty-fire-kitty && sudo bash deploy/setup-lightsail.sh <ip-with-dashes>.sslip.io <project-id> <project-number> <app-id>
   ```
3. Press Enter and wait until it says it is finished (a few minutes; it downloads no AI models). Keep this tab open the whole time. If it stops or disconnects, open **Connect using SSH** again and paste the same line: it picks up safely where it can.
4. Running it again later updates the server in place.

### 7. Give the server your owner passphrase (2 minutes)
Right after step 6, in the same window.
1. Type: `sudo bash deploy/owner-setup.sh`
2. It asks for a **passphrase**: make one up. It unlocks posting on the web page, for you only. It asks twice, to be sure.
3. Then it asks for an optional key for the desktop app's other way to post. Press **Enter** to skip it.
4. Nothing shows on screen while you type. That is normal.
5. Never paste the passphrase to the agent.

### 7b. Connect YouTube (about 15 minutes)
After step 7. This lets your click post straight to YouTube Shorts with YouTube's own API.

In the Google Cloud console (console.cloud.google.com), project `clips-kitty-fire-kitty`:
1. **APIs & Services** > **Library** > search **YouTube Data API v3** > **Enable**.
2. **Google Auth Platform** > **Branding**: app name `Clips Kitty Fire Kitty`, and the support email: pick a Google Group you own if you have one, otherwise the account email Google offers (in Testing mode only you see it). Developer contact: the same. **Save**.
3. **Google Auth Platform** > **Audience**: User type **External**, Publishing status **Testing**. Under **Test users**, **Add users** > your own Google account (the one that owns the channel) > **Save**.
4. **Google Auth Platform** > **Data Access** > **Add or remove scopes** > tick `https://www.googleapis.com/auth/youtube` (Manage your YouTube account) > **Update** > **Save**. It is the only YouTube scope Google's device sign-in allows that can upload.
5. **Google Auth Platform** > **Clients** > **Create client** > Application type **TVs and Limited Input devices** > name `Clips Kitty Fire Kitty server` > **Create**. Keep the window with the **client ID** and **client secret** open.

Then in the SSH window:
6. Type: `sudo bash deploy/youtube-connect.sh`
7. Paste the **client ID**, press Enter, then the **client secret**, press Enter. Nothing shows while you type.
8. It shows an address (`https://www.google.com/device`) and a code. On your PC, open the address, type the code, pick your channel, click past "Google hasn't verified this app" (**Continue**: it is your own app), and press **Allow**.
9. It says **Connected to the YouTube channel "..."**. The sign-in is saved on the server for the engine only (a 0600 file), never in the repo.
10. In Testing mode Google ends the sign-in after **7 days**. The page then says "Sign in again"; run step 6 again (press Enter at the client ID question to reuse the saved client). Never paste the client secret to the agent.
11. Before you submit: **Google Auth Platform** > **Audience** > **Publish app** (In production, free; the "unverified app" warning only shows to you), then run `sudo bash deploy/youtube-connect.sh --production`, so the sign-in does not end after 7 days during judging.

### 4b. Let the agents' test browser in, then lock it down (3 minutes)
When a builder asks for it.
1. The agent gives you a **debug token** (a long code).
2. Firebase console > **App Check** > **Apps** > the three dots next to your `web` app > **Manage debug tokens** > **Add** > paste it > **Save**.
3. Then **App Check** > **APIs** tab > **Firebase AI Logic** > **Enforce**. If it already says Enforced, leave it.
4. The order matters: if enforcement is on before the debug token is added, the agents' tests are refused.

### 10. The sample and the finished example (about 15 minutes, mostly waiting)
After step 7, once the page is online. Without this, **Try a sample gameplay recording** answers that the sample is not on the server yet, and the finished example stays hidden.
1. On the page, click **Owner** at the bottom and type your passphrase.
2. Click **Upload a video** and pick `gta6_sample.mp4`, the sample file the agent made (a 9-minute GTA 6 cut under CC BY). In the layout picker, drag **Webcam** onto the facecam and **Game** round the gameplay, then click **Use this layout**. Keep the tab open until its clips show: the tab sends the speech to Gemini.
3. In the SSH window, type:
   `sudo bash deploy/public-example.sh`
   It lists the finished videos, newest first. The first column is the video id.
4. Make that video the sample. The agent gives you this line with the credit filled in:
   `sudo bash deploy/make-sample.sh <video-id> "<credit text>" "<credit link>"`
   The credit names the video's creator, as CC BY asks, so it stays on the server and never goes in the repo. It copies the run's Gemini transcript, so a visitor's sample run skips speech to text. The sample's layout comes from the script, not from the boxes you placed.
5. Make the same video the finished example:
   `sudo bash deploy/public-example.sh <video-id>`
   This restarts the engine, which stops any run in progress, so do it before judges visit. A run is deleted after 24 hours unless it is the example, so do steps 3 to 5 the same day as the upload.

## How the page goes online (the agent does this, on your go)
On your PC, after step 8 and with `ui/.env.hosted.local` filled in:

```
npm --prefix ui run build:hosted
npx firebase-tools deploy --only hosting --project <project-id>
```

The page is then at `https://<project-id>.web.app`. `firebase.json` holds the page's security header; its `<engine-host>` placeholder is replaced with the server's sslip.io name before the deploy.

## After judging (Dec 16 or later)
Only you click these. About 10 minutes.

1. **The server.** lightsail.aws.amazon.com > the `clips-kitty-fire-kitty` instance > the three dots > **Delete** > confirm. Then **Networking** > the static IP > **Delete** (a static IP that is not attached to a server is billed). Keep no snapshots. The passphrase and the YouTube sign-in were only on that server, so they go with it. The sign-in is revoked in item 5.
2. **The page.** Tell the agent "put up the ended page". It copies `deploy/ended.html.template` (with the links filled in) in place of the app and runs the same deploy command. The page keeps the name Clips Kitty Fire Kitty, its description, its sharing image and the Clips Kitty link, so search engines and AI assistants keep tying it to Clips Kitty. It says the demo has ended and links to the free Clips Kitty desktop app and to the code. The Firebase project can stay on the free Spark plan at no cost.
3. **The repo** stays public with its `buildhybridai-2026` tag. You decide later whether to archive it (Settings > Archive this repository).
4. **The App Check debug token.** Firebase console > **App Check** > **Apps** > the three dots next to your `web` app > **Manage debug tokens** > delete every token. A debug token lets whoever holds it past App Check for as long as it exists, and the project stays.
5. **The YouTube sign-in.** myaccount.google.com/permissions > **Clips Kitty Fire Kitty** > **Delete all connections**. Then in the Google Cloud console > **Google Auth Platform** > **Clients**, delete the `Clips Kitty Fire Kitty server` client.
6. **Optional clean-up:** in the Google Cloud console you can delete the reCAPTCHA key. Keep the Firebase project: deleting it takes the Clips Kitty Fire Kitty page down, and with it the link to Clips Kitty.
