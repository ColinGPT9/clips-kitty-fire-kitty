/** Firebase for the Clips Kitty Fire Kitty page: the app, App Check, AI Logic and
 *  Remote Config (design section 5, "Firebase init").
 *
 *  The web config comes from VITE_FIREBASE_* at build time (ui/.env.hosted.local,
 *  git-ignored). With none set, firebaseConfigured() is false and the page
 *  says "This page is not set up yet" instead of failing.
 *
 *  Remote Config holds four values only: the two model names and two device
 *  numbers. Its defaults are the same values, so a failed fetch changes
 *  nothing. */
import { initializeApp, type FirebaseApp } from 'firebase/app'
import { getAI, GoogleAIBackend, type AI } from 'firebase/ai'
import {
  getToken,
  initializeAppCheck,
  ReCaptchaEnterpriseProvider,
  type AppCheck
} from 'firebase/app-check'
import {
  fetchAndActivate,
  getRemoteConfig,
  getValue,
  type RemoteConfig
} from 'firebase/remote-config'

/** The four Remote Config values, with their defaults. */
export interface HybridSettings {
  /** Cloud Gemini for pipeline prompts. */
  cloud_model: string
  /** Cloud Gemini for the AI Chat panel (function calling). */
  box_model: string
  /** A prompt runs on the device only if prompt + schema + answer fit in this. */
  device_token_budget: number
  /** Seconds the device gets before the cloud is asked too. */
  device_race_s: number
}

export const DEFAULT_SETTINGS: HybridSettings = {
  cloud_model: 'gemini-3.5-flash-lite',
  box_model: 'gemini-3.5-flash-lite',
  device_token_budget: 8000,
  device_race_s: 120
}

export interface FirebaseHandles {
  app: FirebaseApp
  appCheck: AppCheck
  ai: AI
  rc: RemoteConfig
  settings: HybridSettings
}

function fakeAi(): boolean {
  return import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1'
}

/** Whether this build has a Firebase web config and an App Check key. The
 *  dev fake counts as set up, so the page can be tried before the project
 *  exists. */
export function firebaseConfigured(): boolean {
  if (fakeAi()) return true
  const env = import.meta.env
  return Boolean(
    env.VITE_FIREBASE_API_KEY &&
      env.VITE_FIREBASE_PROJECT_ID &&
      env.VITE_FIREBASE_APP_ID &&
      env.VITE_RECAPTCHA_SITE_KEY
  )
}

/** Remote Config values, each falling back to its default when missing or
 *  out of range. */
export function readSettings(get: (key: keyof HybridSettings) => string): HybridSettings {
  const text = (key: 'cloud_model' | 'box_model'): string => get(key).trim() || DEFAULT_SETTINGS[key]
  const num = (key: 'device_token_budget' | 'device_race_s', max: number): number => {
    const n = Number(get(key))
    return Number.isFinite(n) && n > 0 && n <= max ? n : DEFAULT_SETTINGS[key]
  }
  return {
    cloud_model: text('cloud_model'),
    box_model: text('box_model'),
    // Under the 9216-token on-device limit, whatever Remote Config says.
    device_token_budget: num('device_token_budget', 9216),
    device_race_s: num('device_race_s', 600)
  }
}

let ready: Promise<FirebaseHandles> | null = null

async function start(): Promise<FirebaseHandles> {
  if (!firebaseConfigured() || fakeAi()) {
    throw new Error('This page is not set up yet.')
  }
  const env = import.meta.env
  const app = initializeApp({
    apiKey: env.VITE_FIREBASE_API_KEY,
    authDomain: env.VITE_FIREBASE_AUTH_DOMAIN || undefined,
    projectId: env.VITE_FIREBASE_PROJECT_ID,
    storageBucket: env.VITE_FIREBASE_STORAGE_BUCKET || undefined,
    messagingSenderId: env.VITE_FIREBASE_MESSAGING_SENDER_ID || undefined,
    appId: env.VITE_FIREBASE_APP_ID
  })
  // Dev server only, and before initializeAppCheck: the console then prints
  // a debug token to register in the Firebase console. Never in a build.
  if (import.meta.env.DEV) {
    ;(self as unknown as { FIREBASE_APPCHECK_DEBUG_TOKEN?: boolean }).FIREBASE_APPCHECK_DEBUG_TOKEN = true
  }
  const appCheck = initializeAppCheck(app, {
    provider: new ReCaptchaEnterpriseProvider(String(env.VITE_RECAPTCHA_SITE_KEY)),
    isTokenAutoRefreshEnabled: true
  })
  const ai = getAI(app, { backend: new GoogleAIBackend() })
  const rc = getRemoteConfig(app)
  rc.settings.minimumFetchIntervalMillis = 3600000
  rc.settings.fetchTimeoutMillis = 8000
  rc.defaultConfig = { ...DEFAULT_SETTINGS }
  // The defaults if it fails: Remote Config is a convenience, not a need.
  await fetchAndActivate(rc).catch(() => false)
  const settings = readSettings((key) => {
    try {
      return getValue(rc, key).asString()
    } catch {
      return ''
    }
  })
  return { app, appCheck, ai, rc, settings }
}

/** Firebase, started once. Rejects with "This page is not set up yet." when
 *  the build has no config. */
export function firebaseReady(): Promise<FirebaseHandles> {
  if (!ready) {
    ready = start()
    // A failed start can be tried again (a reload is not the only way out).
    ready.catch(() => {
      ready = null
    })
  }
  return ready
}

/** The four values; the defaults when Firebase isn't running (the dev fake). */
export async function hybridSettings(): Promise<HybridSettings> {
  if (fakeAi()) return { ...DEFAULT_SETTINGS }
  return (await firebaseReady()).settings
}

/** A fresh App Check token for the engine's X-Firebase-AppCheck header. */
export async function appCheckToken(): Promise<string> {
  const { appCheck } = await firebaseReady()
  const { token } = await getToken(appCheck, false)
  return token
}
