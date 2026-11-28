// env: {}
/** The device's schema asks for every clip's title, every window's score and
 *  3 to 10 search terms; the cloud keeps the plain schema; everything else
 *  is untouched. */
import assert from 'node:assert/strict'
import { deviceSchema, INTENT_TERMS } from '../deviceSchema'
import { runPromptWith, type BridgePrompt, type GenerateRequest, type HybridDeps } from '../hybrid'
import { toFirebaseSchema } from '../schema'
import { DEFAULT_SETTINGS } from '../firebase'
import pipeline from './pipelineSchemas.json'
import { never, run, test } from './harness'

const S = pipeline as Record<string, Record<string, unknown>>
type J = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

// Shaped like analysis/metadata.py and analysis/highlights.py build them.
const TITLES_PROMPT =
  'Write titles for these 3 clips from "GTA 6 sample".\n\nCLIP 0:\nwe got the money\n\nCLIP 1:\n(no speech)\n\nCLIP 2 (scoreboard 2-1):\nrun run run'
const WINDOWS_PROMPT =
  'Score each window.\n\nWINDOW 0 [12.0s - 40.0s] (loud):\nhands up\naudio peak\n\nWINDOW 1 [80.5s - 110.0s]:\ndrive\n'

function copy<T>(v: T): T {
  return JSON.parse(JSON.stringify(v))
}

test('Writing titles: exactly one item per CLIP block, the rest unchanged', () => {
  const before = copy(S.BATCH_SCHEMA)
  const out = deviceSchema('Writing titles', TITLES_PROMPT, S.BATCH_SCHEMA) as J
  assert.equal(out.properties.items.minItems, 3)
  assert.equal(out.properties.items.maxItems, 3)
  delete out.properties.items.minItems
  delete out.properties.items.maxItems
  assert.deepEqual(out, before)
  assert.deepEqual(S.BATCH_SCHEMA, before, 'the input is not changed')
})

test('Picking clips over windows: exactly one score per WINDOW block', () => {
  const out = deviceSchema('Picking clips', WINDOWS_PROMPT, S.WINDOWS_SCHEMA) as J
  assert.equal(out.properties.clips.minItems, 2)
  assert.equal(out.properties.clips.maxItems, 2)
})

test('Picking clips from the transcript (no WINDOW blocks) is untouched', () => {
  const prompt = 'TRANSCRIPT:\n[12.0s] we got the money\n[15.0s] WINDOW 3 [ is not at a line start here'
  assert.equal(deviceSchema('Picking clips', prompt, S.CLIPS_SCHEMA), S.CLIPS_SCHEMA)
})

test('Reading your request: every target has 3 to 10 terms', () => {
  const before = copy(S.INTENT_SCHEMA)
  const out = deviceSchema('Reading your request', 'focus: the robberies', S.INTENT_SCHEMA) as J
  const terms = out.properties.targets.items.properties.terms
  assert.equal(terms.minItems, INTENT_TERMS.min)
  assert.equal(terms.maxItems, INTENT_TERMS.max)
  assert.deepEqual([INTENT_TERMS.min, INTENT_TERMS.max], [3, 10])
  assert.deepEqual(S.INTENT_SCHEMA, before)
})

test('other purposes, unknown shapes, no count and no schema pass through', () => {
  assert.equal(deviceSchema('Ranking clips', TITLES_PROMPT, S.ORDER_SCHEMA), S.ORDER_SCHEMA)
  assert.equal(deviceSchema('Writing titles', 'no clip blocks', S.BATCH_SCHEMA), S.BATCH_SCHEMA)
  assert.equal(deviceSchema('Writing titles', TITLES_PROMPT, S.METADATA_SCHEMA), S.METADATA_SCHEMA)
  assert.equal(deviceSchema('Thinking', WINDOWS_PROMPT, S.WINDOWS_SCHEMA), S.WINDOWS_SCHEMA)
  assert.equal(deviceSchema('Reading your request', 'x', S.CLIPS_SCHEMA), S.CLIPS_SCHEMA)
  assert.equal(deviceSchema('Writing titles', TITLES_PROMPT, null), null)
})

function deps(seen: { device: unknown[]; requests: GenerateRequest[] }, status: 'available' | 'unavailable' = 'available'): HybridDeps {
  let clock = 0
  return {
    settings: { ...DEFAULT_SETTINGS },
    hasDeviceApi: true,
    availability: async () => status,
    device: (schema) => {
      seen.device.push(schema)
      return {
        generateContent: async (req) => {
          seen.requests.push(req)
          return { response: { text: () => '{"items": []}', inferenceSource: 'on_device' } }
        }
      }
    },
    cloud: {
      generateContent: async (req) => {
        seen.requests.push(req)
        return { response: { text: () => '{"items": []}', inferenceSource: 'in_cloud' } }
      }
    },
    wait: (ms) => (ms === DEFAULT_SETTINGS.device_race_s * 1000 ? never() : Promise.resolve()),
    now: () => (clock += 5)
  }
}

const titles = (over: Partial<BridgePrompt> = {}): BridgePrompt => ({
  id: 'p_t',
  purpose: 'Writing titles',
  kind: 'json',
  prompt: TITLES_PROMPT,
  schema: S.BATCH_SCHEMA,
  max_output_tokens: null,
  ...over
})

test('runPromptWith: the device gets the tight schema, the badge stays "On your device"', async () => {
  const seen = { device: [] as unknown[], requests: [] as GenerateRequest[] }
  const a = await runPromptWith(deps(seen), titles())
  assert.deepEqual([a.source, a.reason, a.model], ['on_device', 'fits', 'gemini-nano'])
  assert.equal((seen.device[0] as J).properties.items.minItems, 3)
  // The request (what the cloud reads) still carries the plain schema.
  const config = seen.requests[0].generationConfig as J
  assert.deepEqual(config.responseSchema, toFirebaseSchema(S.BATCH_SCHEMA))
})

test('runPromptWith: the cloud path never sees the tight schema', async () => {
  const seen = { device: [] as unknown[], requests: [] as GenerateRequest[] }
  const a = await runPromptWith(deps(seen, 'unavailable'), titles())
  assert.deepEqual([a.source, a.reason], ['in_cloud', 'device_unavailable'])
  assert.equal(seen.device.length, 0)
  assert.ok(!JSON.stringify(seen.requests[0]).includes('minItems'))
})

test('runPromptWith: a prompt that is not tightened gets its schema as before', async () => {
  const seen = { device: [] as unknown[], requests: [] as GenerateRequest[] }
  await runPromptWith(deps(seen), titles({ purpose: 'Ranking clips', schema: S.ORDER_SCHEMA }))
  await runPromptWith(deps(seen), titles({ kind: 'text', schema: null }))
  assert.deepEqual(seen.device, [S.ORDER_SCHEMA, null])
})

void run()
