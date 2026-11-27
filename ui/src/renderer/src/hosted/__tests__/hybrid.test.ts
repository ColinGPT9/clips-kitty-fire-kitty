// env: {}
/** runPrompt's decision with fake models: device when it fits (schema tokens
 *  counted), cloud when too long or unavailable, our cloud retry when the
 *  device throws, the race, the JSON check, the badges. */
import assert from 'node:assert/strict'
import {
  buildRequest,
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

void run()
