/** The build-time settings the hosted page reads (Vite puts them in at build
 *  time; ui/.env.hosted.example lists them). Declared here rather than with
 *  `vite/client`, whose `*.png` module would clash with env.d.ts.
 *
 *  In the desktop build none of the VITE_ values is set, so every hosted
 *  branch is dead code there. */
interface ImportMetaEnv {
  DEV: boolean
  PROD: boolean
  MODE: string
  /** '1' only in `npm run build:hosted` and its dev server. */
  readonly VITE_HOSTED?: string
  readonly VITE_ENGINE_URL?: string
  readonly VITE_SOURCE_URL?: string
  readonly VITE_FIREBASE_API_KEY?: string
  readonly VITE_FIREBASE_AUTH_DOMAIN?: string
  readonly VITE_FIREBASE_PROJECT_ID?: string
  readonly VITE_FIREBASE_STORAGE_BUCKET?: string
  readonly VITE_FIREBASE_MESSAGING_SENDER_ID?: string
  readonly VITE_FIREBASE_APP_ID?: string
  readonly VITE_RECAPTCHA_SITE_KEY?: string
  /** Dev server only (hosted/fakeAi.ts). build:hosted refuses either one. */
  readonly VITE_FAKE_AI?: string
  readonly VITE_FAKE_APPCHECK_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
