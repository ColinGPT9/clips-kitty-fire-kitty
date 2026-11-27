// env: {}
/** The bridge loop against a fake engine: a prompt is answered and posted
 *  back, a failure is reported, 204 means "nothing yet", a network error
 *  pauses 3 s, and the activity list follows. */
import assert from 'node:assert/strict'
import {
  activityState,
  PAGE_ID,
  pollOnce,
  resetActivity,
  RETRY_MS,
  runLoop,
  subscribeActivity,
  type LoopDeps
} from '../bridgeLoop'
import type { BridgeAnswer, BridgePrompt } from '../hybrid'
import { run, test } from './harness'

interface Sent {
  path: string
  body: unknown
}

function engine(replies: (Response | Error)[]): { fetch: LoopDeps['fetch']; sent: Sent[]; asked: string[] } {
  const sent: Sent[] = []
  const asked: string[] = []
  return {
    sent,
    asked,
    fetch: async (path, init) => {
      if (init?.method === 'POST') {
        sent.push({ path, body: JSON.parse(String(init.body)) })
        return new Response(null, { status: 204 })
      }
      asked.push(path)
      const next = replies.shift() ?? new Response(null, { status: 204 })
      if (next instanceof Error) throw next
      return next
    }
  }
}

const PROMPT: BridgePrompt = {
  id: 'p_7f3a',
  job_id: 12,
  purpose: 'Picking clips',
  kind: 'json',
  prompt: 'pick',
  schema: null,
  max_output_tokens: null,
  deadline_s: 300
}

const ANSWER: BridgeAnswer = { text: '{"clips": []}', source: 'on_device', reason: 'fits', model: 'gemini-nano', ms: 14 }

function deps(fetch: LoopDeps['fetch'], runFn: LoopDeps['run'], polls = 1): LoopDeps & { waits: number[] } {
  const waits: number[] = []
  let polled = 0
  return {
    fetch: (path, init) => {
      if (init?.method !== 'POST') polled += 1
      return fetch(path, init)
    },
    run: runFn,
    wait: async (ms) => {
      waits.push(ms)
    },
    now: () => 1000,
    running: () => polled < polls,
    waits
  }
}

test('a prompt is answered with Gemini and the answer posted back', async () => {
  resetActivity()
  const e = engine([Response.json(PROMPT)])
  let changes = 0
  const stop = subscribeActivity(() => (changes += 1))
  const ok = await pollOnce(deps(e.fetch, async () => ANSWER))
  stop()
  assert.equal(ok, true)
  assert.equal(e.asked[0], `/hosted/prompts/next?wait=25&page=${PAGE_ID}`)
  assert.match(PAGE_ID, /^[0-9a-f]{16}$/)
  assert.deepEqual(e.sent, [{ path: '/hosted/prompts/p_7f3a/answer', body: ANSWER }])
  const [row] = activityState()
  assert.deepEqual(
    [row.id, row.purpose, row.source, row.reason, row.ms, row.state],
    ['p_7f3a', 'Picking clips', 'on_device', 'fits', 14, 'done']
  )
  assert.equal(changes, 2) // running, then done
})

test('a prompt Gemini could not answer is reported as failed', async () => {
  resetActivity()
  const e = engine([Response.json(PROMPT)])
  await pollOnce(
    deps(e.fetch, async () => {
      throw new Error('The cloud is not answering.')
    })
  )
  assert.deepEqual(e.sent, [{ path: '/hosted/prompts/p_7f3a/fail', body: { message: 'The cloud is not answering.' } }])
  assert.equal(activityState()[0].state, 'failed')
})

test('204 is "nothing yet" and adds no row', async () => {
  resetActivity()
  const e = engine([new Response(null, { status: 204 })])
  assert.equal(await pollOnce(deps(e.fetch, async () => ANSWER)), true)
  assert.deepEqual(activityState(), [])
  assert.deepEqual(e.sent, [])
})

test('a network error or a refusal pauses the loop 3 s', async () => {
  resetActivity()
  const e = engine([new Error('offline'), new Response('{"detail": "App Check"}', { status: 401 }), Response.json(PROMPT)])
  const d = deps(e.fetch, async () => ANSWER, 3)
  await runLoop(d)
  assert.deepEqual(d.waits, [RETRY_MS, RETRY_MS])
  assert.equal(e.sent.length, 1)
})

test('the list keeps the newest rows first', async () => {
  resetActivity()
  const e = engine([Response.json(PROMPT), Response.json({ ...PROMPT, id: 'p_2', purpose: 'Writing titles' })])
  await runLoop(deps(e.fetch, async () => ANSWER, 2))
  assert.deepEqual(activityState().map((r) => r.id), ['p_2', 'p_7f3a'])
})

void run()
