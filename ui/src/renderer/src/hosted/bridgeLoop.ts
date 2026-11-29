/** The page's half of "Gemini in your browser" (design section 2, "The page
 *  loop"): while the page is open, ask the engine for the next prompt, answer
 *  it with Gemini, and send the answer back.
 *
 *  A long-poll over fetch, not EventSource: every request must carry the App
 *  Check header, which EventSource can't send. A chain of awaited fetches
 *  with no timers keeps going in a background tab. One prompt at a time; a
 *  3 s pause after a network error.
 *
 *  While Gemini works on a prompt, the page says "still working" every 15 s
 *  (GET /hosted/prompts/next?take=0, hosted/bridge.py). Then a tab closed in
 *  the middle of a prompt is noticed about a minute later, not after the
 *  whole ANSWER_S. Each pause starts after a fetch has come back, never
 *  from inside another timer, so Chrome does not stretch it to a minute in a
 *  background tab (its intensive throttling only slows chained timers).
 *
 *  The activity list (ActivityList.tsx) reads the rows here: one per prompt,
 *  with its purpose, where it ran and why. */
import { hostedFetch } from './hostedFetch'
import { runPrompt, type BridgeAnswer, type BridgePrompt, type Reason, type Source } from './hybrid'

export interface ActivityRow {
  id: string
  purpose: string
  source: Source | null
  reason: Reason | ''
  ms: number
  state: 'running' | 'done' | 'failed'
  /** When it started (Date.now()). */
  at: number
  /** While running: a plain line such as "Gemini is busy, trying again in
   *  20 s" (hybrid.ts busyText). */
  note?: string
}

/** How many rows the list keeps. */
export const MAX_ROWS = 50
export const WAIT_S = 25
export const RETRY_MS = 3000
/** How often the page says "still working" while it runs a prompt. */
export const HEARTBEAT_MS = 15000

let rows: ActivityRow[] = []
const listeners = new Set<() => void>()

export function activityState(): ActivityRow[] {
  return rows
}

export function subscribeActivity(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function setRow(row: ActivityRow): void {
  const i = rows.findIndex((r) => r.id === row.id)
  rows = i === -1 ? [row, ...rows].slice(0, MAX_ROWS) : rows.map((r, j) => (j === i ? row : r))
  for (const listener of [...listeners]) listener()
}

/** A random id per page load: a prompt taken by an older load (the visitor
 *  reloaded) is offered again to this one. */
export const PAGE_ID = Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) =>
  b.toString(16).padStart(2, '0')
).join('')

export interface LoopDeps {
  fetch(path: string, init?: RequestInit): Promise<Response>
  run(p: BridgePrompt, onStatus?: (text: string | null) => void): Promise<BridgeAnswer>
  wait(ms: number): Promise<void>
  /** The pause between "still working" calls while a prompt runs. Without
   *  it, none are sent (most tests). */
  beat?(ms: number): Promise<void>
  now(): number
  /** Until this says stop (tests); the page never stops. */
  running(): boolean
}

function message(e: unknown): string {
  const text = e instanceof Error ? e.message : String(e)
  return text.slice(0, 500) || 'Gemini did not answer.'
}

/** One poll: wait for a prompt, answer it, report. False when the poll
 *  itself failed (the caller pauses). */
export async function pollOnce(deps: LoopDeps): Promise<boolean> {
  let res: Response
  try {
    res = await deps.fetch(`/hosted/prompts/next?wait=${WAIT_S}&page=${PAGE_ID}`)
  } catch {
    return false
  }
  if (res.status === 204) return true
  if (!res.ok) return false
  let p: BridgePrompt
  try {
    p = (await res.json()) as BridgePrompt
  } catch {
    return false
  }
  if (!p || typeof p.id !== 'string') return true

  const row: ActivityRow = {
    id: p.id,
    purpose: p.purpose || 'Thinking',
    source: null,
    reason: '',
    ms: 0,
    state: 'running',
    at: deps.now()
  }
  setRow(row)
  const id = encodeURIComponent(p.id)
  const post = (path: string, body: unknown): Promise<Response> =>
    deps.fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  let finished = false
  const beat = deps.beat
  if (beat) {
    const still = `/hosted/prompts/next?take=0&page=${PAGE_ID}`
    void (async () => {
      // One at once, so the engine knows this page heartbeats, then one
      // every HEARTBEAT_MS until the prompt is answered or failed.
      while (!finished) {
        await deps.fetch(still).catch(() => undefined)
        if (finished) break
        await beat(HEARTBEAT_MS)
      }
    })()
  }
  try {
    const onStatus = (text: string | null): void => {
      if (!finished) setRow(text ? { ...row, note: text } : row)
    }
    const answer = await deps.run(p, onStatus)
    finished = true
    setRow({ ...row, source: answer.source, reason: answer.reason, ms: answer.ms, state: 'done' })
    await post(`/hosted/prompts/${id}/answer`, answer).catch(() => undefined)
  } catch (e) {
    finished = true
    setRow({ ...row, state: 'failed', ms: Math.round(deps.now() - row.at) })
    await post(`/hosted/prompts/${id}/fail`, { message: message(e) }).catch(() => undefined)
  }
  return true
}

/** The loop, with its parts given (tests). */
export async function runLoop(deps: LoopDeps): Promise<void> {
  while (deps.running()) {
    const ok = await pollOnce(deps)
    if (!ok && deps.running()) await deps.wait(RETRY_MS)
  }
}

let started = false

/** Starts the loop once App Check is ready. Safe to call twice. */
export function startBridgeLoop(): void {
  if (started) return
  started = true
  const go = async (): Promise<void> => {
    if (!(import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1')) {
      const { firebaseReady } = await import('./firebase')
      // Not set up, or App Check failed: the page says so; try again later.
      for (;;) {
        try {
          await firebaseReady()
          break
        } catch {
          await new Promise((r) => setTimeout(r, 15000))
        }
      }
    }
    await runLoop({
      fetch: hostedFetch,
      run: runPrompt,
      wait: (ms) => new Promise((r) => setTimeout(r, ms)),
      beat: (ms) => new Promise((r) => setTimeout(r, ms)),
      now: () => Date.now(),
      running: () => true
    })
  }
  void go()
}

/** Tests only: forget the rows. */
export function resetActivity(): void {
  rows = []
  for (const listener of [...listeners]) listener()
}
