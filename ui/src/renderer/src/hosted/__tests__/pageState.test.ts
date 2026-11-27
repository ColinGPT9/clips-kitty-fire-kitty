// env: {}
/** How the page reads the engine's replies, with the shapes the engine
 *  really sends: GET /hosted/session (hosted/session.py), POST /hosted/owner
 *  (hosted/owner.py), and GET /jobs/{id} with its progress block
 *  (server/jobs.py progress_snapshot). Also the plan card's words. */
import assert from 'node:assert/strict'
import { planPlatforms, planTime } from '../../lib/planText'
import { isStopped, jobVideoId, readOwnerToken, readProgress, readSession } from '../pageState'
import { run, test } from './harness'

/** GET /hosted/session as hosted/session.py writes it. */
const SESSION = {
  visitor: 'a'.repeat(32),
  owner: false,
  queue: { job_id: 42, status: 'queued', position: 2, minutes: 4 },
  videos: [],
  limits: {
    upload_max_mb: 300,
    upload_max_minutes: 6,
    uploads_per_day_per_ip: 3,
    runs_per_day: 3,
    animations_per_day: 5,
    box_messages_per_hour: 30
  },
  source_url: 'https://github.com/ColinGPT9/clips-kitty-fire-kitty',
  samples: [{ name: 'gta6', title: 'The sample', credit_text: 'Someone', credit_url: 'https://example.com', licence: 'CC BY 4.0' }],
  public_video_ids: ['pub1'],
  media_token: 'v.1795846566.mac'
}

test("the session's limits, queue and active job are read from the engine's own names", () => {
  const s = readSession(SESSION)
  assert.equal(s.maxUploadMb, 300)
  assert.equal(s.maxUploadMinutes, 6)
  assert.equal(s.activeJobId, 42)
  assert.equal(s.position, 2)
  assert.equal(s.etaMinutes, 4)
  assert.equal(s.mediaToken, 'v.1795846566.mac')
  assert.deepEqual(s.publicVideoIds, ['pub1'])
  assert.equal(s.samples[0].licence, 'CC BY 4.0')
})

test('a session with nothing waiting, or nothing at all, gets safe values', () => {
  const s = readSession({ ...SESSION, queue: { job_id: null, status: null, position: null, minutes: null }, limits: {} })
  assert.equal(s.activeJobId, null)
  assert.equal(s.position, null)
  assert.equal(s.maxUploadMb, 500)
  assert.equal(s.maxUploadMinutes, 10)
  const empty = readSession(null)
  assert.deepEqual([empty.activeJobId, empty.samples, empty.owner], [null, [], false])
})

test("the owner passphrase reply's token is read: {owner_token, expires_in}", () => {
  assert.equal(readOwnerToken({ owner_token: '1795846566.1dfd', expires_in: 43200 }), '1795846566.1dfd')
  assert.equal(readOwnerToken({ detail: 'That passphrase is not right.' }), '')
  assert.equal(readOwnerToken(null), '')
})

test('a run stopped because the page closed is "stopped", not failed', () => {
  const gone =
    'Stopped: the Clips Kitty Fire Kitty page was closed, and Gemini runs in that page. Open the page again and press Retry.'
  assert.equal(isStopped('failed', gone), true)
  assert.equal(isStopped('cancelled', ''), true)
  assert.equal(isStopped('failed', 'Gemini took too long to answer. Press Retry to try again.'), false)
})

test("a running job's progress block is read; none gives null", () => {
  const job = {
    id: 3,
    status: 'running',
    video_id: 'up_abc',
    progress: { stage: 'clips', label: 'Picking clips', percent: 47, eta_seconds: 80, elapsed_seconds: 70 }
  }
  assert.deepEqual(readProgress(job), { label: 'Picking clips', percent: 47, etaSeconds: 80 })
  assert.deepEqual(readProgress({ progress: { stage: 'transcribe', label: '', percent: 140, eta_seconds: null } }), {
    label: 'transcribe',
    percent: 100,
    etaSeconds: null
  })
  assert.equal(readProgress({ id: 3, status: 'running' }), null)
  assert.equal(readProgress({ progress: null }), null)
  assert.equal(jobVideoId(job), 'up_abc')
  assert.equal(jobVideoId({}), '')
})

test('the plan card shows local times and platform names', () => {
  const when = planTime('2026-11-27T18:43:17Z', 'en-US')
  assert.ok(!when.includes('T18') && !when.endsWith('Z'), when)
  assert.match(when, /Nov/)
  assert.equal(planTime('soon'), 'soon')
  assert.equal(planTime(''), '')
  assert.equal(planPlatforms(['youtube', 'tiktok', 'other']), 'YouTube, TikTok, other')
})

void run()
