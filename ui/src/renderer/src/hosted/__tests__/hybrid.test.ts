// env: {}
/** runPrompt's decision with fake models: device when it fits (schema tokens
 *  counted), cloud when too long or unavailable, our cloud retry when the
 *  device throws, the race, the JSON check, the badges. */
import assert from 'node:assert/strict'
import {
  BUSY_ATTEMPTS,
  BUSY_JITTER_MS,
  BUSY_TOTAL_MS,
  BUSY_WAITS_MS,
  DEADLINE_MARGIN_MS,
  busyText,
  buildRequest,
  googleRetryMs,
  isBusyError,
  PLAIN_RETRY_MS,
  countAnswer,
  countsState,
  REASON_TEXT,
  runPromptWith,
  schemaTokens,
  subscribeCounts,
  withRace,
  type BridgePrompt,
  type DeviceStatus,
  type GenerateRequest,
  type HybridDeps,
  type ModelLike
} from '../hybrid'
import { DEFAULT_SETTINGS } from '../firebase'
import { fakeRunPrompt, fakeSpeech, setFakeDeviceStatus } from '../fakeAi'
import pipeline from './pipelineSchemas.json'
import { never, run, test } from './harness'

const SCHEMA = (pipeline as Record<string, Record<string, unknown>>).CLIPS_SCHEMA

interface Fake {
  deps: HybridDeps
  calls: { device: number; cloud: number; schemas: unknown[]; requests: GenerateRequest[] }
  waits: number[]
}

function answerOf(text: string, source = 'on_device'): Awaited<ReturnType<ModelLike['generateContent']>> {
  return { response: { text: () => text, inferenceSource: source } }
}

function fake(opts: {
  status?: DeviceStatus
  api?: boolean
  device?: () => Promise<ReturnType<typeof answerOf>>
  cloud?: (n: number) => Promise<ReturnType<typeof answerOf>>
  /** The race timer fires at once (otherwise it never does). */
  raceFires?: boolean
}): Fake {
  const calls = { device: 0, cloud: 0, schemas: [] as unknown[], requests: [] as GenerateRequest[] }
  const waits: number[] = []
  let clock = 0
  const deps: HybridDeps = {
    settings: { ...DEFAULT_SETTINGS },
    hasDeviceApi: opts.api ?? true,
    availability: async () => opts.status ?? 'available',
    device: (schema) => {
      calls.schemas.push(schema)
      return {
        generateContent: async (req) => {
          calls.device += 1
          calls.requests.push(req)
          return (opts.device ?? (async () => answerOf('{"clips": []}')))()
        }
      }
    },
    cloud: {
      generateContent: async (req) => {
        calls.cloud += 1
        calls.requests.push(req)
        return (opts.cloud ?? (async () => answerOf('{"clips": [1]}', 'in_cloud')))(calls.cloud)
      }
    },
    wait: (ms) => {
      waits.push(ms)
      const race = ms === DEFAULT_SETTINGS.device_race_s * 1000
      return race && !opts.raceFires ? never() : Promise.resolve()
    },
    now: () => (clock += 5)
  }
  return { deps, calls, waits }
}

const prompt = (over: Partial<BridgePrompt> = {}): BridgePrompt => ({
  id: 'p_1',
  purpose: 'Picking clips',
  kind: 'json',
  prompt: 'x'.repeat(3000),
  schema: SCHEMA,
  max_output_tokens: null,
  ...over
})

test('a prompt that fits runs on the device, with its schema', async () => {
  const f = fake({})
  const a = await runPromptWith(f.deps, prompt())
  assert.equal(a.source, 'on_device')
  assert.equal(a.reason, 'fits')
  assert.equal(a.model, 'gemini-nano')
  assert.equal(a.text, '{"clips": []}')
  assert.equal(f.calls.device, 1)
  assert.equal(f.calls.cloud, 0)
  assert.deepEqual(f.calls.schemas, [SCHEMA])
  assert.ok(a.ms >= 0)
})

test('the schema counts against the device budget', async () => {
  // 1000 (prompt) + 1500 (answer) fits in 8000 on its own...
  const bigSchema = { type: 'object', properties: { a: { type: 'string', description: 'y'.repeat(17000) } } }
  assert.ok(schemaTokens(bigSchema) > 5500)
  const f = fake({})
  const a = await runPromptWith(f.deps, prompt({ schema: bigSchema }))
  // ...but not with the schema's tokens added.
  assert.equal(a.source, 'in_cloud')
  assert.equal(a.reason, 'too_long')
  assert.equal(f.calls.device, 0)
})

test('too long goes to the cloud and never touches the device', async () => {
  const f = fake({})
  const a = await runPromptWith(f.deps, prompt({ prompt: 'x'.repeat(30000) }))
  assert.deepEqual([a.source, a.reason, a.model], ['in_cloud', 'too_long', DEFAULT_SETTINGS.cloud_model])
  assert.equal(f.calls.device, 0)
  assert.equal(f.calls.cloud, 1)
})

test('max_output_tokens is counted instead of the default', async () => {
  const f = fake({})
  const a = await runPromptWith(f.deps, prompt({ max_output_tokens: 7000 }))
  assert.equal(a.reason, 'too_long')
})

test('no device model, or no API at all, goes to the cloud with the reason', async () => {
  for (const status of ['downloadable', 'downloading', 'unavailable'] as DeviceStatus[]) {
    const a = await runPromptWith(fake({ status }).deps, prompt())
    assert.deepEqual([a.source, a.reason], ['in_cloud', 'device_unavailable'], status)
  }
  const a = await runPromptWith(fake({ api: false }).deps, prompt())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'no_device_api'])
})

test('a device error is retried in the cloud', async () => {
  const f = fake({
    device: async () => {
      throw new Error('QuotaExceededError')
    }
  })
  const a = await runPromptWith(f.deps, prompt())
  assert.deepEqual([a.source, a.reason, a.text], ['in_cloud', 'device_error', '{"clips": [1]}'])
  assert.equal(f.calls.cloud, 1)
})

test('a slow device is raced by the cloud after device_race_s', async () => {
  const f = fake({ device: () => never(), raceFires: true })
  const a = await runPromptWith(f.deps, prompt())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'device_slow'])
  assert.equal(f.waits[0], DEFAULT_SETTINGS.device_race_s * 1000)
  assert.equal(f.calls.cloud, 1)
})

test('withRace: the device wins before the timer, and a failed cloud waits for the device', async () => {
  let release: (v: string) => void = () => undefined
  const slow = new Promise<string>((r) => (release = r))
  let fire: () => void = () => undefined
  const timer = new Promise<void>((r) => (fire = r))
  const raced = withRace(slow, 10, async () => {
    throw new Error('cloud down')
  }, () => timer)
  fire()
  setTimeout(() => release('device text'), 5)
  assert.deepEqual(await raced, { value: 'device text', by: 'device' })
  assert.deepEqual(await withRace(Promise.resolve('fast'), 10, () => never<string>(), () => never()), {
    value: 'fast',
    by: 'device'
  })
  await assert.rejects(withRace(Promise.reject(new Error('x')), 10, () => never<string>(), () => never()))
})

test('a device answer that is not JSON is asked again in the cloud', async () => {
  const f = fake({ device: async () => answerOf('Sure! Here are the clips: ...') })
  const a = await runPromptWith(f.deps, prompt())
  assert.deepEqual([a.source, a.reason, a.text], ['in_cloud', 'device_bad_json', '{"clips": [1]}'])
})

test('a text prompt is not JSON-checked', async () => {
  const f = fake({ device: async () => answerOf('<!doctype html><p>hi</p>') })
  const a = await runPromptWith(f.deps, prompt({ kind: 'text', schema: null, prompt: 'write html' }))
  assert.deepEqual([a.source, a.reason], ['on_device', 'fits'])
  assert.deepEqual(f.calls.schemas, [null])
})

test("the SDK's own cloud choice shows as cloud", async () => {
  const f = fake({ device: async () => answerOf('{"clips": []}', 'in_cloud') })
  const a = await runPromptWith(f.deps, prompt())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'device_unavailable'])
})

test('a cloud failure is retried once after 2 s, then fails', async () => {
  const f = fake({
    status: 'unavailable',
    cloud: async (n) => {
      if (n === 1) throw new Error('503')
      return answerOf('{"ok": 1}', 'in_cloud')
    }
  })
  const a = await runPromptWith(f.deps, prompt())
  assert.equal(a.text, '{"ok": 1}')
  assert.deepEqual(f.waits, [2000])
  const g = fake({
    status: 'unavailable',
    cloud: async () => {
      throw new Error('down')
    }
  })
  await assert.rejects(runPromptWith(g.deps, prompt()), /down/)
  assert.equal(g.calls.cloud, 2)
})

test('the request carries the cloud schema and the answer size', () => {
  const req = buildRequest(prompt({ max_output_tokens: 2048 }))
  assert.equal(req.contents[0].role, 'user')
  assert.equal((req.contents[0].parts[0] as { text: string }).text.length, 3000)
  const config = req.generationConfig as Record<string, unknown>
  assert.equal(config.responseMimeType, 'application/json')
  assert.equal(config.maxOutputTokens, 2048)
  assert.ok(!JSON.stringify(config.responseSchema).includes('additionalProperties'))
  assert.equal(buildRequest(prompt({ kind: 'text', schema: null })).generationConfig, undefined)
})

test('the visit counts and every reason has words', () => {
  const seen: number[] = []
  const stop = subscribeCounts(() => seen.push(countsState().onDevice + countsState().cloud))
  countAnswer('on_device')
  countAnswer('in_cloud')
  stop()
  countAnswer('in_cloud')
  assert.deepEqual(countsState(), { onDevice: 1, cloud: 2 })
  assert.deepEqual(seen, [1, 2])
  for (const [reason, words] of Object.entries(REASON_TEXT)) {
    if (reason !== 'fits') assert.ok(words && !words.includes('—'), reason)
  }
})

// ---- speech (kind 'audio') ---------------------------------------------------

const SPEECH_SCHEMA = {
  type: 'object',
  properties: {
    language: { type: 'string' },
    segments: {
      type: 'array',
      items: {
        type: 'object',
        properties: { start: { type: 'number' }, end: { type: 'number' }, text: { type: 'string' } },
        required: ['start', 'end', 'text']
      }
    }
  },
  required: ['language', 'segments']
}

const SPEECH_WORDS = 'Speech goes to cloud Gemini: Firebase AI Logic sends only text and pictures to Gemini Nano.'

const audioPrompt = (over: Partial<BridgePrompt> = {}): BridgePrompt => ({
  id: 'p_a1',
  purpose: 'Transcribing speech',
  kind: 'audio',
  prompt: 'Transcribe exactly what the people in this audio say.',
  schema: SPEECH_SCHEMA,
  max_output_tokens: 4096,
  audio: { mime: 'audio/mpeg', data: 'SUQzBAAAAAAA', seconds: 64 },
  ...over
})

test('an audio prompt goes to the cloud with its sound and never touches the device', async () => {
  for (const opts of [{}, { status: 'unavailable' as DeviceStatus }, { api: false }]) {
    const f = fake({ ...opts, cloud: async () => answerOf('{"language":"en","segments":[]}', 'in_cloud') })
    let asked = 0
    f.deps.availability = async () => {
      asked += 1
      return 'available'
    }
    const a = await runPromptWith(f.deps, audioPrompt())
    assert.deepEqual([a.source, a.reason, a.model], ['in_cloud', 'audio_cloud_only', DEFAULT_SETTINGS.cloud_model])
    assert.equal(f.calls.device, 0)
    assert.deepEqual(f.calls.schemas, [], 'no device model was made')
    assert.equal(asked, 0, 'the device was not even asked if it is ready')
    assert.equal(f.calls.cloud, 1)
    const parts = f.calls.requests[0].contents[0].parts as unknown as Record<string, unknown>[]
    const inline = parts.filter((part) => 'inlineData' in part)
    assert.equal(inline.length, 1)
    assert.deepEqual(inline[0].inlineData, { mimeType: 'audio/mpeg', data: 'SUQzBAAAAAAA' })
    assert.equal((parts[0] as { text: string }).text, audioPrompt().prompt)
  }
})

test('an audio prompt asks for JSON with its schema', () => {
  const config = buildRequest(audioPrompt()).generationConfig as Record<string, unknown>
  assert.equal(config.responseMimeType, 'application/json')
  assert.ok(config.responseSchema, 'the schema is sent')
  assert.ok(JSON.stringify(config.responseSchema).includes('segments'))
  assert.equal(config.maxOutputTokens, 4096)
  // Text and json prompts carry no sound.
  for (const kind of ['json', 'text']) {
    const parts = buildRequest(prompt({ kind, audio: audioPrompt().audio })).contents[0].parts
    assert.equal(parts.length, 1, kind)
  }
})

test('a failed audio prompt is retried once in the cloud after 2 s', async () => {
  const f = fake({
    cloud: async (n) => {
      if (n === 1) throw new Error('503')
      return answerOf('{"language":"en","segments":[]}', 'in_cloud')
    }
  })
  const a = await runPromptWith(f.deps, audioPrompt())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'audio_cloud_only'])
  assert.deepEqual(f.waits, [2000])
  assert.equal(f.calls.cloud, 2)
  assert.equal(f.calls.device, 0)
  const g = fake({
    cloud: async () => {
      throw new Error('down')
    }
  })
  await assert.rejects(runPromptWith(g.deps, audioPrompt()), /down/)
  assert.equal(g.calls.cloud, 2)
})

test('an audio prompt with no sound fails without asking anyone', async () => {
  const f = fake({})
  await assert.rejects(runPromptWith(f.deps, audioPrompt({ audio: null })))
  assert.equal(f.calls.cloud + f.calls.device, 0)
})

test('the speech reason has the agreed words', () => {
  assert.equal(REASON_TEXT.audio_cloud_only, SPEECH_WORDS)
})

test('the stand-in Gemini answers a speech part with schema-valid JSON', async () => {
  setFakeDeviceStatus('available')
  const a = await fakeRunPrompt(audioPrompt())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'audio_cloud_only'])
  const body = JSON.parse(a.text) as { language: unknown; segments: { start: number; end: number; text: string }[] }
  assert.equal(body.language, 'en')
  assert.equal(body.segments.length, 13)
  for (const [i, seg] of body.segments.entries()) {
    assert.equal(typeof seg.start, 'number')
    assert.equal(typeof seg.end, 'number')
    assert.ok(seg.end > seg.start && seg.end <= 64, String(i))
    assert.equal(seg.text, `Fake speech part ${i + 1} for the rehearsal.`)
  }
  assert.deepEqual(fakeSpeech(0).segments, [])
  assert.deepEqual(fakeSpeech(7).segments.map((s) => [s.start, s.end]), [[0, 4.5], [5, 7]])
})

// ---- a busy Gemini: rate limits and overloads are waited out -------------------

/** An error shaped like Firebase AI Logic's AIError for a failed fetch. */
function aiError(status: number, message: string, errorDetails?: unknown[]): Error {
  const e = new Error(`AI: Error fetching from https://x/: [${status} ] ${message} (AI/fetch-error)`) as Error & {
    code: string
    customErrorData: unknown
  }
  e.code = 'fetch-error'
  e.customErrorData = { status, statusText: '', errorDetails }
  return e
}
const QUOTA = (s: string): Error =>
  aiError(429, `You exceeded your current quota. limit: 15 ... Please retry in ${s}s.`)
const HIGH_DEMAND = (): Error => aiError(500, 'This model is currently experiencing high demand. Please try again later.')

/** fake() with a clock that each wait moves forward, no jitter, and the
 *  status lines recorded. */
function busyFake(cloud: (n: number) => Promise<ReturnType<typeof answerOf>>, callMs = 0) {
  const f = fake({ status: 'unavailable', cloud })
  let clock = 0
  const statuses: (string | null)[] = []
  const inner = f.deps.cloud
  f.deps.cloud = {
    generateContent: async (req) => {
      clock += callMs
      return inner.generateContent(req)
    }
  }
  f.deps.wait = async (ms) => {
    // The device race timer never fires here.
    if (ms === DEFAULT_SETTINGS.device_race_s * 1000) return never()
    f.waits.push(ms)
    clock += ms
  }
  f.deps.now = () => clock
  f.deps.random = () => 0
  f.deps.onStatus = (text) => statuses.push(text)
  return { ...f, statuses, clock: () => clock }
}

test('busy errors are told apart from other errors', () => {
  assert.equal(isBusyError(QUOTA('30')), true)
  assert.equal(isBusyError(HIGH_DEMAND()), true)
  assert.equal(isBusyError(aiError(503, 'The service is currently unavailable.')), true)
  assert.equal(isBusyError(aiError(500, 'Internal error encountered.')), false)
  assert.equal(isBusyError(aiError(400, 'Invalid JSON payload')), false)
  assert.equal(isBusyError(new Error('down')), false)
  assert.equal(isBusyError(new Error('503')), false)
  assert.equal(isBusyError(new Error('RESOURCE_EXHAUSTED')), true)
})

test("Google's delay is read from RetryInfo, its JSON copy, or the message", () => {
  const info = [{ '@type': 'type.googleapis.com/google.rpc.RetryInfo', retryDelay: '27s' }]
  assert.equal(googleRetryMs(aiError(429, 'Quota exceeded', info)), 27000)
  assert.equal(googleRetryMs(new Error('Quota [{"@type":"x.RetryInfo","retryDelay":"12s"}]')), 12000)
  assert.equal(googleRetryMs(QUOTA('30.053804678')), 30054)
  assert.equal(googleRetryMs(HIGH_DEMAND()), null)
})

test("a rate limit waits Google's delay plus jitter, says so, and then answers normally", async () => {
  const f = busyFake(async (n) => {
    if (n === 1) throw QUOTA('30.05')
    return answerOf('{"ok": 1}', 'in_cloud')
  })
  f.deps.random = () => 0.5
  const a = await runPromptWith(f.deps, prompt())
  assert.deepEqual([a.text, a.source, a.reason], ['{"ok": 1}', 'in_cloud', 'device_unavailable'])
  assert.deepEqual(f.waits, [30050 + BUSY_JITTER_MS / 2])
  assert.deepEqual(f.statuses, ['Gemini is busy, trying again in 31 s', null])
  assert.equal(busyText(10000), 'Gemini is busy, trying again in 10 s')
})

test('without a delay from Google the waits are 10, 20, 40 s and stop at 4 calls', async () => {
  const f = busyFake(async () => {
    throw HIGH_DEMAND()
  })
  await assert.rejects(runPromptWith(f.deps, prompt()), /high demand/)
  assert.deepEqual(f.waits, BUSY_WAITS_MS)
  assert.equal(f.calls.cloud, BUSY_ATTEMPTS)
  assert.equal(f.statuses.filter((s) => s === null).length, 3)
})

test('a wait that would go past the time cap is not started', async () => {
  // Each call takes 5 s; Google asks for 50 s each time: 5+50+5+50+5 = 115 s,
  // and the next 50 s wait would end at 165 s > 150 s.
  const f = busyFake(async () => {
    throw QUOTA('50')
  }, 5000)
  await assert.rejects(runPromptWith(f.deps, prompt()), /quota/)
  assert.deepEqual(f.waits, [50000, 50000])
  assert.equal(f.calls.cloud, 3)
  assert.ok(f.clock() <= BUSY_TOTAL_MS)
  // One long delay larger than the whole cap fails at once.
  const g = busyFake(async () => {
    throw QUOTA('200')
  })
  await assert.rejects(runPromptWith(g.deps, prompt()))
  assert.deepEqual(g.waits, [])
})

test("no busy wait ends past the bridge's answer deadline", async () => {
  // deadline_s 100 leaves 70 s after the margin: 10 s + 20 s fit, 40 s does not.
  const f = busyFake(async () => {
    throw HIGH_DEMAND()
  }, 1000)
  await assert.rejects(runPromptWith(f.deps, prompt({ deadline_s: 100 })))
  assert.deepEqual(f.waits, [10000, 20000])
  assert.ok(f.clock() <= 100000 - DEADLINE_MARGIN_MS)
})

test('a busy speech part and a busy retry after a device failure wait too', async () => {
  const f = busyFake(async (n) => {
    if (n <= 2) throw QUOTA('20')
    return answerOf('{"language":"en","segments":[]}', 'in_cloud')
  })
  const a = await runPromptWith(f.deps, audioPrompt())
  assert.equal(a.reason, 'audio_cloud_only')
  assert.deepEqual(f.waits, [20000, 20000])
  const g = busyFake(async (n) => {
    if (n === 1) throw HIGH_DEMAND()
    return answerOf('{"clips": [2]}', 'in_cloud')
  })
  g.deps.availability = async () => 'available'
  g.deps.device = () => ({
    generateContent: async () => {
      throw new Error('QuotaExceededError')
    }
  })
  const b = await runPromptWith(g.deps, prompt())
  assert.deepEqual([b.reason, b.text], ['device_error', '{"clips": [2]}'])
  assert.deepEqual(g.waits, [BUSY_WAITS_MS[0]])
})

test('other errors keep the one retry after 2 s, also after a busy wait', async () => {
  const f = busyFake(async (n) => {
    if (n === 1) throw QUOTA('10')
    if (n === 2) throw new Error('down')
    if (n === 3) throw new Error('down again')
    return answerOf('{}', 'in_cloud')
  })
  await assert.rejects(runPromptWith(f.deps, prompt()), /down again/)
  assert.deepEqual(f.waits, [10000, PLAIN_RETRY_MS])
})

test('text and json prompts without errors are unchanged: one call, no wait, no status', async () => {
  for (const p of [prompt(), prompt({ kind: 'text', schema: null, purpose: 'AI Chat' })]) {
    const f = busyFake(async () => answerOf(p.kind === 'json' ? '{"ok": 2}' : 'plain words', 'in_cloud'))
    const a = await runPromptWith(f.deps, p)
    assert.equal(a.text, p.kind === 'json' ? '{"ok": 2}' : 'plain words')
    assert.equal(f.calls.cloud, 1)
    assert.deepEqual([f.waits, f.statuses], [[], []])
  }
})

void run()
