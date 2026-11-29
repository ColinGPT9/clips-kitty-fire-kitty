// env: {}
/** Posting the plan card to YouTube Shorts on the owner's click, against a
 *  fake engine (no Google, no YouTube): the execute body, the watch, the
 *  Short's link and the privacy YouTube applied, failures in plain words. */
import assert from 'node:assert/strict'
import {
  CONNECT_FIRST,
  POLL_LIMIT,
  QUOTA_USED,
  SIGN_IN_AGAIN,
  STILL_GOING,
  STOPPED,
  plainReason,
  postPlan,
  setUploadRows,
  shortUrl,
  uploadRows,
  youtubeReadiness,
  type Json
} from '../youtubePost'
import type { PublishPlanItem } from '../../lib/types'
import { run, test } from './harness'

const item = (clip_id: number, title = `Clip ${clip_id}`): PublishPlanItem => ({
  clip_id,
  title,
  description: '',
  privacy: 'public',
  publish_at: null
})

interface Engine {
  json: Json
  calls: { path: string; method: string; body: unknown }[]
}

/** `publish[id]` answers GET /clips/{id}/publish in turn; the last answer
 *  repeats. `execute` answers POST /publish/plan/execute (or throws it). */
function engine(
  publish: Record<number, unknown[]>,
  execute: unknown | Error = { started: [], skipped: [] }
): Engine {
  const e: Engine = { json: undefined as unknown as Json, calls: [] }
  e.json = async <T,>(path: string, init?: RequestInit): Promise<T> => {
    e.calls.push({ path, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : null })
    if (path === '/publish/plan/execute') {
      if (execute instanceof Error) throw execute
      return execute as T
    }
    const m = /^\/clips\/(\d+)\/publish$/.exec(path)
    if (m) {
      const answers = publish[Number(m[1])] ?? [{ upload: null, job: null }]
      return (answers.length > 1 ? answers.shift() : answers[0]) as T
    }
    throw new Error(`unexpected ${path}`)
  }
  return e
}

const noSleep = async (): Promise<void> => undefined

test('an upload is watched until YouTube has it: link and the applied privacy', async () => {
  const e = engine(
    {
      7: [
        { upload: null, job: null },
        { upload: null, job: { status: 'queued' } },
        { upload: null, job: { status: 'running' } },
        {
          upload: { youtube_id: 'abcDEF12345', uploaded_at: '2026-11-29T22:00:00Z', privacy: 'public', actual_privacy: 'public', state: 'uploaded' },
          job: null,
          last_job: { status: 'done', error: '' }
        }
      ]
    },
    { started: [{ clip_id: 7, publish_job_id: 3, render_job_id: null }], skipped: [] }
  )
  const summary = await postPlan({ json: e.json, sleep: noSleep }, [item(7, 'Best one')])
  // The execute body: each item public, set explicitly.
  const exec = e.calls.find((c) => c.path === '/publish/plan/execute')
  assert.equal(exec?.method, 'POST')
  assert.deepEqual(exec?.body, { items: [{ clip_id: 7, title: 'Best one', privacy: 'public', publish_at: null }] })
  // Before the click's upload, the clip's state was read once.
  assert.equal(e.calls[0].path, '/clips/7/publish')
  assert.equal(summary, 'Posted 1 to YouTube Shorts.')
  const [row] = uploadRows()
  assert.equal(row.state, 'done')
  assert.equal(row.url, 'https://www.youtube.com/shorts/abcDEF12345')
  assert.equal(row.privacy, 'public')
})

test('the privacy YouTube applied is shown, not the one asked for', async () => {
  const e = engine(
    {
      7: [
        { upload: null, job: null },
        { upload: { youtube_id: 'abcDEF12345', uploaded_at: 'x', privacy: 'public', actual_privacy: 'private', state: 'locked_private' }, job: null }
      ]
    },
    { started: [{ clip_id: 7 }], skipped: [] }
  )
  await postPlan({ json: e.json, sleep: noSleep }, [item(7)])
  const [row] = uploadRows()
  assert.equal(row.privacy, 'private')
  assert.equal(row.note, 'YouTube kept this one private.')
})

test('an upload already on YouTube from before is not taken for the new one', async () => {
  const old = { youtube_id: 'oldOLD12345', uploaded_at: '2026-11-01T00:00:00Z', privacy: 'public', actual_privacy: 'public' }
  const e = engine(
    { 7: [{ upload: old, job: null }, { upload: old, job: null, last_job: { status: 'failed', error: 'Your YouTube sign-in has expired. Reconnect it in Settings.' } }] },
    { started: [{ clip_id: 7 }], skipped: [] }
  )
  const summary = await postPlan({ json: e.json, sleep: noSleep }, [item(7)])
  const [row] = uploadRows()
  assert.equal(row.state, 'failed')
  assert.equal(row.note, SIGN_IN_AGAIN)
  assert.equal(row.url, '')
  assert.equal(summary, 'Posted 0 to YouTube Shorts. 1 did not post.')
})

test('a job that stops with no reason, and a skipped clip, say so', async () => {
  const e = engine(
    { 7: [{ upload: null, job: null }, { upload: null, job: null, last_job: null }] },
    { started: [{ clip_id: 7 }], skipped: [{ clip_id: 8, reason: 'Clip 8 has no rendered file yet.' }] }
  )
  await postPlan({ json: e.json, sleep: noSleep }, [item(7), item(8)])
  const rows = uploadRows()
  assert.equal(rows[0].note, STOPPED)
  assert.equal(rows[1].state, 'failed')
  assert.equal(rows[1].note, 'Clip 8 has no rendered file yet.')
})

test('a refused click (not the owner, not connected) throws the plain reason', async () => {
  const e = engine({}, new Error("Posting is on only for the app's owner in this demo."))
  await assert.rejects(postPlan({ json: e.json, sleep: noSleep }, [item(7)]), /only for the app's owner/)
  assert.equal(uploadRows()[0].state, 'failed')
  const words = 'Connect YouTube first: the owner runs deploy/youtube-connect.sh on the server.'
  await assert.rejects(postPlan({ json: engine({}, new Error(words)).json, sleep: noSleep }, [item(7)]), (err: Error) => err.message === words)
})

test('a watch that runs out says it is still uploading', async () => {
  const e = engine({ 7: [{ upload: null, job: null }, { upload: null, job: { status: 'running' } }] }, { started: [{ clip_id: 7 }], skipped: [] })
  let slept = 0
  const summary = await postPlan({ json: e.json, sleep: async () => void (slept += 1) }, [item(7)])
  assert.equal(slept, POLL_LIMIT)
  assert.equal(uploadRows()[0].note, STILL_GOING)
  assert.equal(summary, 'Posted 0 to YouTube Shorts. 1 still uploading.')
  setUploadRows([])
})

test('readiness: the engine’s own ready and message, else the plain fallbacks', async () => {
  const answer = (body: unknown | Error): Json => (async () => {
    if (body instanceof Error) throw body
    return body
  }) as Json
  assert.deepEqual(await youtubeReadiness(answer({ enabled: true, connected: true, ready: true, message: '' })), { ready: true, note: '' })
  const expired = 'Sign in again: the YouTube sign-in expires after 7 days in Testing mode. The owner runs deploy/youtube-connect.sh on the server.'
  assert.deepEqual(await youtubeReadiness(answer({ enabled: true, connected: true, ready: false, message: expired })), { ready: false, note: expired })
  assert.deepEqual(await youtubeReadiness(answer({ enabled: false })), { ready: false, note: CONNECT_FIRST })
  assert.deepEqual(await youtubeReadiness(answer({ enabled: true, connected: false })), { ready: false, note: CONNECT_FIRST })
  assert.deepEqual(await youtubeReadiness(answer({ enabled: true, connected: true, quota: { remaining: 0 } })), { ready: false, note: QUOTA_USED })
  assert.deepEqual(await youtubeReadiness(answer({ enabled: true, connected: true, quota: { remaining: 4 } })), { ready: true, note: '' })
  assert.deepEqual(await youtubeReadiness(answer(new Error('Not part of the web demo.'))), { ready: false, note: CONNECT_FIRST })
})

test('one click posts at most ten, and says the rest wait', async () => {
  const many = Array.from({ length: 12 }, (_, i) => item(i + 1))
  const e = engine({}, { started: [], skipped: [] })
  const summary = await postPlan({ json: e.json, sleep: noSleep }, many)
  const exec = e.calls.find((c) => c.path === '/publish/plan/execute')
  assert.equal((exec?.body as { items: unknown[] }).items.length, 10)
  assert.match(summary, /2 more wait: the web version posts 10 at a time\./)
  setUploadRows([])
})

test('plain reasons and Short links', () => {
  assert.equal(plainReason('YouTube is on but no channel is connected. Connect one in Settings.'), CONNECT_FIRST)
  assert.equal(plainReason('Your YouTube connection has expired. Reconnect it in Settings.'), SIGN_IN_AGAIN)
  assert.equal(plainReason('YouTube quota exceeded'), QUOTA_USED)
  // An upload session running out is not the sign-in.
  assert.equal(
    plainReason('The upload session expired before it finished. Nothing was published.'),
    'The upload session expired before it finished. Nothing was published.'
  )
  assert.equal(shortUrl('abcDEF12345'), 'https://www.youtube.com/shorts/abcDEF12345')
  assert.equal(shortUrl('../evil'), '')
  assert.equal(shortUrl(''), '')
})

void run()
