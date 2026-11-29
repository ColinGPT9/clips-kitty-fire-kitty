/** Gemini for every prompt the pipeline makes, on this computer when it can
 *  (design section 2, "The page side").
 *
 *  runPrompt(p) answers one prompt the engine handed over the bridge:
 *  1. Pick where: on the device only if Chrome's model is available and the
 *     prompt, its schema and the answer fit in the device budget (tokens
 *     counted cautiously at 3 characters each; Chrome counts the schema
 *     against the input). Otherwise the cloud, with the reason.
 *  2. On the device, a PREFER_ON_DEVICE model with the schema as
 *     responseConstraint and the system line as an initial prompt (the device
 *     reads neither systemInstruction nor responseSchema). One instance per
 *     schema, since those options are fixed per instance. The device's
 *     schema asks for every item the prompt lists (deviceSchema.ts).
 *  3. Our own cloud retry: PREFER_ON_DEVICE does not fall back when the
 *     device call itself throws, so an error goes to an ONLY_IN_CLOUD model.
 *  4. The race: if the device has not answered in device_race_s, the cloud is
 *     asked too and the first answer wins ("device slow").
 *  5. The JSON check: a device answer that isn't JSON is asked again in the
 *     cloud. A cloud failure is retried once after 2 s; a busy Gemini (rate
 *     limit or overload) is waited out instead (cloudCall).
 *  6. The badge: where it ran (inferenceSource) and why.
 *  7. Speech (kind 'audio'): always the cloud, with the sound as inlineData
 *     and the JSON schema; the device model is never asked.
 *
 *  The logic is runPromptWith(deps, p), so tests drive it with fake models. */
import {
  getGenerativeModel,
  InferenceMode,
  type GenerateContentRequest,
  type SchemaRequest,
  type GenerativeModel
} from 'firebase/ai'
import { firebaseReady, type HybridSettings } from './firebase'
import { toFirebaseSchema } from './schema'
import { deviceSchema } from './deviceSchema'

/** One prompt from GET /hosted/prompts/next. */
export interface BridgePrompt {
  id: string
  job_id?: number | null
  purpose: string
  kind: 'json' | 'text' | 'audio' | string
  prompt: string
  /** Only for kind 'audio': one part of the video's sound, base64. */
  audio?: { mime: string; data: string; seconds: number } | null
  schema?: Record<string, unknown> | null
  max_output_tokens?: number | null
  deadline_s?: number
}

export type Source = 'on_device' | 'in_cloud'

/** Why it ran where it ran. 'fits' is the plain on-device case. */
export type Reason =
  | 'fits'
  | 'too_long'
  | 'device_unavailable'
  | 'no_device_api'
  | 'device_error'
  | 'device_slow'
  | 'device_bad_json'
  | 'audio_cloud_only'

/** The body of POST /hosted/prompts/{id}/answer. */
export interface BridgeAnswer {
  text: string
  source: Source
  reason: Reason
  model: string
  ms: number
}

export type DeviceStatus = 'available' | 'downloadable' | 'downloading' | 'unavailable'

/** The one system line, given to the device as an initial prompt and to the
 *  cloud as systemInstruction. */
export const SYS = 'Answer exactly as the prompt asks. When it asks for JSON, return only the JSON.'

/** What an answer without max_output_tokens is assumed to need. */
export const DEFAULT_ANSWER_TOKENS = 1500

export const DEVICE_MODEL = 'gemini-nano'

/** The parts of a Firebase GenerativeModel this file uses. */
export type GenerateRequest = GenerateContentRequest
export interface ModelLike {
  generateContent(req: GenerateRequest): Promise<{ response: { text(): string; inferenceSource?: string } }>
}

export interface HybridDeps {
  settings: HybridSettings
  /** False when this browser has no LanguageModel at all. */
  hasDeviceApi: boolean
  availability(): Promise<DeviceStatus>
  /** The PREFER_ON_DEVICE model for this schema (null: a text prompt). */
  device(schema: Record<string, unknown> | null): ModelLike
  cloud: ModelLike
  wait(ms: number): Promise<void>
  now(): number
  /** 0 to 1, for the jitter on a busy wait (Math.random when left out). */
  random?(): number
  /** A line for this prompt's row while it waits on a busy Gemini (null
   *  clears it). Left out, nothing is shown. */
  onStatus?(text: string | null): void
}

/** Cautious token count: 3 characters a token. */
export function estimateTokens(text: string): number {
  return Math.ceil(String(text ?? '').length / 3)
}

export function schemaTokens(schema: unknown): number {
  return schema ? Math.ceil(JSON.stringify(schema).length / 3) : 0
}

/** Device or cloud, before anything runs. Returns null for "the device". */
export function chooseCloudReason(
  p: BridgePrompt,
  hasDeviceApi: boolean,
  status: DeviceStatus,
  budget: number
): Reason | null {
  // Firebase AI Logic sends only text and pictures to Gemini Nano, so sound
  // always goes to the cloud. Checked first, so the reason is never another.
  if (p.kind === 'audio') return 'audio_cloud_only'
  if (!hasDeviceApi) return 'no_device_api'
  if (status !== 'available') return 'device_unavailable'
  if (p.kind !== 'json' && p.kind !== 'text') return 'device_unavailable'
  const need = estimateTokens(p.prompt) + schemaTokens(p.schema) + (p.max_output_tokens ?? DEFAULT_ANSWER_TOKENS)
  if (need > budget) return 'too_long'
  return null
}

/** The request both paths get. The cloud reads generationConfig; the
 *  device reads its own instance's responseConstraint. */
export function buildRequest(p: BridgePrompt): GenerateRequest {
  const generationConfig: NonNullable<GenerateRequest['generationConfig']> = {}
  // An audio prompt asks for JSON too (its phrases, with their times).
  if (p.kind === 'json' || p.kind === 'audio') {
    generationConfig.responseMimeType = 'application/json'
    if (p.schema) generationConfig.responseSchema = toFirebaseSchema(p.schema) as SchemaRequest
  }
  if (p.max_output_tokens) generationConfig.maxOutputTokens = p.max_output_tokens
  const parts: GenerateRequest['contents'][number]['parts'] = [{ type: 'text', text: p.prompt }]
  if (p.kind === 'audio' && p.audio) {
    parts.push({ type: 'inlineData', inlineData: { mimeType: p.audio.mime, data: p.audio.data } })
  }
  return {
    contents: [{ role: 'user', parts }],
    ...(Object.keys(generationConfig).length ? { generationConfig } : {})
  }
}

export function isJson(text: string): boolean {
  try {
    JSON.parse(text)
    return true
  } catch {
    return false
  }
}

type Settled<T> = { ok: true; value: T; by: 'device' | 'cloud' } | { ok: false; error: unknown; by: 'device' | 'cloud' }

function settle<T>(p: Promise<T>, by: 'device' | 'cloud'): Promise<Settled<T>> {
  return p.then(
    (value) => ({ ok: true as const, value, by }),
    (error) => ({ ok: false as const, error, by })
  )
}

/** The device call, raced by the cloud once it has taken raceMs. */
export async function withRace<T>(
  device: Promise<T>,
  raceMs: number,
  cloud: () => Promise<T>,
  wait: (ms: number) => Promise<void>
): Promise<{ value: T; by: 'device' | 'cloud' }> {
  const dev = settle(device, 'device')
  const first = await Promise.race([dev, wait(raceMs).then(() => 'timeout' as const)])
  if (first !== 'timeout') {
    if (first.ok) return { value: first.value, by: 'device' }
    throw first.error
  }
  const cl = settle(cloud(), 'cloud')
  const a = await Promise.race([dev, cl])
  if (a.ok) return { value: a.value, by: a.by }
  const b = await (a.by === 'device' ? cl : dev)
  if (b.ok) return { value: b.value, by: b.by }
  throw a.by === 'cloud' ? a.error : b.error
}

// ---- a busy Gemini ---------------------------------------------------------------
//
// The free tier allows a few requests a minute for the whole Firebase project,
// and Gemini sometimes says it is under high demand. Those errors are waited
// out: the delay Google gives (RetryInfo's retryDelay, or "retry in N s" in the
// message) plus a little jitter, else 10 s, 20 s, 40 s. At most BUSY_ATTEMPTS
// calls and about BUSY_TOTAL_MS in all, well inside the bridge's 300 s answer
// deadline (hosted/bridge.py ANSWER_S).

/** The waits when Google gives no delay. */
export const BUSY_WAITS_MS = [10000, 20000, 40000]
/** Cloud calls per prompt, the first one included. */
export const BUSY_ATTEMPTS = 4
/** No wait starts that would end past this, counted from the first call. */
export const BUSY_TOTAL_MS = 150000
/** Up to this much is added to each busy wait, so pages don't retry in step. */
export const BUSY_JITTER_MS = 1500
/** The wait after any other cloud failure (one retry, as before). */
export const PLAIN_RETRY_MS = 2000
/** No busy wait ends later than this before the bridge's answer deadline
 *  (the prompt's deadline_s), so a slow device plus busy waits still answer
 *  in time. */
export const DEADLINE_MARGIN_MS = 30000

interface ErrorLike {
  message?: unknown
  customErrorData?: { status?: unknown; errorDetails?: unknown }
}

function errorMessage(e: unknown): string {
  const m = (e as ErrorLike | null)?.message
  return typeof m === 'string' ? m : String(e ?? '')
}

/** The HTTP status Firebase AI Logic's AIError carries (customErrorData.status),
 *  else the "[429 ...]" it writes into its message. */
export function errorStatus(e: unknown): number | null {
  const s = (e as ErrorLike | null)?.customErrorData?.status
  if (typeof s === 'number') return s
  const m = /\[(\d{3})\b/.exec(errorMessage(e))
  return m ? Number(m[1]) : null
}

/** A rate limit (429 / RESOURCE_EXHAUSTED) or an overload (503, or a 500 that
 *  says "high demand" / UNAVAILABLE / overloaded). */
export function isBusyError(e: unknown): boolean {
  const status = errorStatus(e)
  const text = errorMessage(e)
  if (status === 429 || status === 503 || /RESOURCE_EXHAUSTED/.test(text)) return true
  if (status === 500 || status === null) return /high demand|\bUNAVAILABLE\b|overloaded/i.test(text)
  return false
}

/** "30s", "1.5s", "30.05s" to ms. */
function durationMs(value: unknown): number | null {
  if (typeof value === 'string') {
    const m = /^\s*(\d+(?:\.\d+)?)s\s*$/.exec(value)
    if (m) return Math.round(Number(m[1]) * 1000)
  } else if (value && typeof value === 'object') {
    const d = value as { seconds?: unknown; nanos?: unknown }
    const sec = Number(d.seconds ?? 0)
    const nanos = Number(d.nanos ?? 0)
    if (Number.isFinite(sec) && Number.isFinite(nanos)) return Math.round(sec * 1000 + nanos / 1e6)
  }
  return null
}

/** The wait Google asked for, in ms, or null. Reads the RetryInfo detail
 *  (customErrorData.errorDetails), then the message, where Firebase also
 *  copies the details as JSON. */
export function googleRetryMs(e: unknown): number | null {
  const details = (e as ErrorLike | null)?.customErrorData?.errorDetails
  if (Array.isArray(details)) {
    for (const d of details) {
      const delay = (d as { retryDelay?: unknown } | null)?.retryDelay
      const ms = durationMs(delay)
      if (ms !== null) return ms
    }
  }
  const text = errorMessage(e)
  const inJson = /"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/.exec(text)
  if (inJson) return Math.round(Number(inJson[1]) * 1000)
  const inWords = /retry in (\d+(?:\.\d+)?)\s*(ms|s)\b/i.exec(text)
  if (inWords) return Math.round(Number(inWords[1]) * (inWords[2].toLowerCase() === 'ms' ? 1 : 1000))
  return null
}

/** The plain words the activity row shows while it waits. */
export function busyText(ms: number): string {
  return `Gemini is busy, trying again in ${Math.max(1, Math.round(ms / 1000))} s`
}

/** One cloud call. Any failure but a busy Gemini is retried once after 2 s;
 *  a busy Gemini is waited out (see above). deadlineAt (deps.now() time):
 *  no busy wait ends past it. */
export async function cloudCall(
  deps: HybridDeps,
  req: GenerateRequest,
  deadlineAt = Infinity
): Promise<string> {
  const started = deps.now()
  let plainRetried = false
  let busyWaits = 0
  for (let attempt = 1; ; attempt += 1) {
    try {
      return (await deps.cloud.generateContent(req)).response.text()
    } catch (e) {
      if (attempt >= BUSY_ATTEMPTS) throw e
      let delay: number
      if (isBusyError(e)) {
        const given = googleRetryMs(e)
        const base = given ?? BUSY_WAITS_MS[Math.min(busyWaits, BUSY_WAITS_MS.length - 1)]
        delay = Math.round(base + (deps.random ?? Math.random)() * BUSY_JITTER_MS)
        const end = deps.now() + delay
        if (end - started > BUSY_TOTAL_MS || end > deadlineAt) throw e
        busyWaits += 1
        deps.onStatus?.(busyText(delay))
      } else {
        if (plainRetried) throw e
        plainRetried = true
        delay = PLAIN_RETRY_MS
      }
      try {
        await deps.wait(delay)
      } finally {
        if (busyWaits) deps.onStatus?.(null)
      }
    }
  }
}

/** runPrompt with its models given: the whole decision, for tests. */
export async function runPromptWith(deps: HybridDeps, p: BridgePrompt): Promise<BridgeAnswer> {
  const started = deps.now()
  const req = buildRequest(p)
  const deadlineAt = started + (p.deadline_s ?? 300) * 1000 - DEADLINE_MARGIN_MS
  const cloudModel = deps.settings.cloud_model
  const done = (text: string, source: Source, reason: Reason): BridgeAnswer => ({
    text,
    source,
    reason,
    model: source === 'on_device' ? DEVICE_MODEL : cloudModel,
    ms: Math.max(0, Math.round(deps.now() - started))
  })

  // Sound: the cloud only. The device model is never made or asked.
  if (p.kind === 'audio') {
    if (!p.audio || !p.audio.data) throw new Error('The speech part came with no sound.')
    return done(await cloudCall(deps, req, deadlineAt), 'in_cloud', 'audio_cloud_only')
  }

  // The device's own schema asks for every item the prompt lists
  // (deviceSchema.ts); the cloud keeps the plain one in req.
  const onDeviceSchema = p.kind === 'json' ? deviceSchema(p.purpose, p.prompt, p.schema) : null
  const status = deps.hasDeviceApi ? await deps.availability().catch(() => 'unavailable' as const) : 'unavailable'
  const cloudReason = chooseCloudReason(
    { ...p, schema: onDeviceSchema ?? p.schema },
    deps.hasDeviceApi,
    status,
    deps.settings.device_token_budget
  )
  if (cloudReason) return done(await cloudCall(deps, req, deadlineAt), 'in_cloud', cloudReason)

  let text: string
  let source: Source
  let reason: Reason
  try {
    const raced = await withRace(
      deps.device(onDeviceSchema).generateContent(req),
      deps.settings.device_race_s * 1000,
      () => deps.cloud.generateContent(req),
      deps.wait
    )
    text = raced.value.response.text()
    if (raced.by === 'cloud') {
      source = 'in_cloud'
      reason = 'device_slow'
    } else if (raced.value.response.inferenceSource === 'in_cloud') {
      // The SDK itself chose the cloud (the model went away in between).
      source = 'in_cloud'
      reason = 'device_unavailable'
    } else {
      source = 'on_device'
      reason = 'fits'
    }
  } catch {
    return done(await cloudCall(deps, req, deadlineAt), 'in_cloud', 'device_error')
  }
  if (p.kind === 'json' && source === 'on_device' && !isJson(text)) {
    return done(await cloudCall(deps, req, deadlineAt), 'in_cloud', 'device_bad_json')
  }
  return done(text, source, reason)
}

// ---- this visit's counts -----------------------------------------------------

export interface Counts {
  onDevice: number
  cloud: number
}

let counts: Counts = { onDevice: 0, cloud: 0 }
const countListeners = new Set<() => void>()

export function countsState(): Counts {
  return counts
}

export function subscribeCounts(listener: () => void): () => void {
  countListeners.add(listener)
  return () => {
    countListeners.delete(listener)
  }
}

export function countAnswer(source: Source): void {
  counts = source === 'on_device' ? { ...counts, onDevice: counts.onDevice + 1 } : { ...counts, cloud: counts.cloud + 1 }
  for (const listener of [...countListeners]) listener()
}

/** The words beside a badge, in English (the UI passes them through t()). */
export const BADGE_TEXT: Record<Source, string> = {
  on_device: 'On your device',
  in_cloud: 'Cloud'
}

export const REASON_TEXT: Record<Reason, string> = {
  fits: '',
  too_long: 'too long for the device',
  device_unavailable: "Gemini Nano isn't ready on this computer",
  no_device_api: "this browser can't run Gemini Nano",
  device_error: 'device failed, retried in the cloud',
  device_slow: 'device slow, finished in the cloud',
  device_bad_json: 'device answer was not valid JSON, retried in the cloud',
  audio_cloud_only: 'Speech goes to cloud Gemini: Firebase AI Logic sends only text and pictures to Gemini Nano.'
}

// ---- Chrome's model and the real Firebase models --------------------------------

interface LanguageModelApi {
  availability(options?: unknown): Promise<string>
  create(options?: unknown): Promise<{ destroy?: () => void }>
}

/** Chrome's Prompt API, when this browser has it. */
export function languageModel(): LanguageModelApi | null {
  const lm = (globalThis as { LanguageModel?: LanguageModelApi }).LanguageModel
  return lm && typeof lm.availability === 'function' ? lm : null
}

/** Text in, text out, English. Without image input the device needs no
 *  multimodal flag (the SDK's default asks for image input too). */
export const CREATE_OPTIONS = {
  expectedInputs: [{ type: 'text' as const, languages: ['en'] }],
  expectedOutputs: [{ type: 'text' as const, languages: ['en'] }],
  initialPrompts: [{ role: 'system' as const, content: [{ type: 'text' as const, value: SYS }] }]
}

function asStatus(value: string): DeviceStatus {
  return value === 'available' || value === 'downloadable' || value === 'downloading' ? value : 'unavailable'
}

/** Whether Gemini Nano can run here, for the Gemini panel. */
export async function deviceStatus(): Promise<DeviceStatus> {
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') return (await import('./fakeAi')).fakeDeviceStatus()
  const lm = languageModel()
  if (!lm) return 'unavailable'
  try {
    return asStatus(await lm.availability(CREATE_OPTIONS))
  } catch {
    return 'unavailable'
  }
}

interface Models {
  settings: HybridSettings
  cloud: GenerativeModel
  deviceFirst: GenerativeModel
  bySchema: Map<string, GenerativeModel>
  device(schema: Record<string, unknown> | null): GenerativeModel
}

let models: Promise<Models> | null = null

/** The two kinds of model instance, made once (and one device instance per
 *  schema, made when first needed). */
function realModels(): Promise<Models> {
  if (!models) {
    models = firebaseReady().then(({ ai, settings }) => {
      const inCloudParams = { model: settings.cloud_model, systemInstruction: SYS }
      const deviceModel = (schema: Record<string, unknown> | null): GenerativeModel =>
        getGenerativeModel(ai, {
          mode: InferenceMode.PREFER_ON_DEVICE,
          inCloudParams,
          onDeviceParams: {
            createOptions: CREATE_OPTIONS,
            ...(schema ? { promptOptions: { responseConstraint: schema } } : {})
          }
        })
      const m: Models = {
        settings,
        cloud: getGenerativeModel(ai, { mode: InferenceMode.ONLY_IN_CLOUD, inCloudParams }),
        deviceFirst: deviceModel(null),
        bySchema: new Map(),
        device(schema) {
          if (!schema) return m.deviceFirst
          const key = JSON.stringify(schema)
          let found = m.bySchema.get(key)
          if (!found) {
            found = deviceModel(schema)
            m.bySchema.set(key, found)
          }
          return found
        }
      }
      return m
    })
    models.catch(() => {
      models = null
    })
  }
  return models
}

/** Download Gemini Nano. Must run from a click (Chrome's rule). Progress
 *  runs from 0 to 1. Uses the SDK's initializeDeviceModel, or Chrome's own
 *  LanguageModel.create({monitor}) when the SDK can't start it. */
export async function downloadDeviceModel(onProgress: (p: number) => void): Promise<void> {
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') return (await import('./fakeAi')).fakeDownload(onProgress)
  const lm = languageModel()
  if (!lm) throw new Error("This browser can't run Gemini Nano.")
  // The click's user activation lasts a few seconds: ask Chrome first when
  // Firebase isn't ready, so the gesture is not spent waiting for it.
  const m = await Promise.race([realModels(), new Promise<null>((r) => setTimeout(() => r(null), 1500))]).catch(
    () => null
  )
  if (m && typeof m.deviceFirst.initializeDeviceModel === 'function') {
    try {
      await m.deviceFirst.initializeDeviceModel(onProgress)
      return
    } catch {
      /* Chrome's own call below */
    }
  }
  await lm.create({
    ...CREATE_OPTIONS,
    monitor(monitor: { addEventListener: (t: string, f: (e: { loaded: number }) => void) => void }) {
      monitor.addEventListener('downloadprogress', (e) => onProgress(e.loaded))
    }
  })
}

/** Answer one bridge prompt with Gemini. */
export async function runPrompt(
  p: BridgePrompt,
  onStatus?: (text: string | null) => void
): Promise<BridgeAnswer> {
  let answer: BridgeAnswer
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') {
    answer = await (await import('./fakeAi')).fakeRunPrompt(p)
  } else {
    const m = await realModels()
    const lm = languageModel()
    answer = await runPromptWith(
      {
        settings: m.settings,
        hasDeviceApi: lm !== null,
        availability: deviceStatus,
        device: (schema) => m.device(schema),
        cloud: m.cloud,
        wait: (ms) => new Promise((r) => setTimeout(r, ms)),
        now: () => performance.now(),
        onStatus
      },
      p
    )
  }
  countAnswer(answer.source)
  return answer
}
