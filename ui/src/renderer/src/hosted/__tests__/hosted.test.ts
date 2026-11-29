// env: {"VITE_HOSTED": "1", "DEV": true, "VITE_FAKE_AI": "1", "VITE_FAKE_APPCHECK_TOKEN": "fake-token", "VITE_ENGINE_URL": "https://engine.test/"}
/** The hosted build's shared-file switches, against a fake engine that, like
 *  the hosted one, answers 404 on /agent/*: the AI Chat panel is ready, its
 *  messages run in the page over /mcp (the official client, and the
 *  hand-written fallback), every request carries the three headers, and clip
 *  links carry the media token. */
import assert from 'node:assert/strict'
import { api } from '../../lib/api'
import { chatApi, hostedChat, models, sendChat, status } from '../../lib/chatTransport'
import { headers, mediaToken, ownerToken, setMediaToken, setOwnerToken, visitorId } from '../hostedFetch'
import { connectMcp, connectSdk } from '../mcpClient'
import tools from './toolSchemas.json'
import { run, test } from './harness'
import { layoutStepModule } from './layoutStep.test'

interface Seen {
  method: string
  url: string
  headers: Record<string, string>
  body: unknown
}

const seen: Seen[] = []
let sessions = 0
let expireNext = false

function lower(h: HeadersInit | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  new Headers(h).forEach((v, k) => (out[k] = v))
  return out
}

/** The hosted engine, as far as these calls go. /mcp speaks the 2025 form
 *  that hosted/mcp_http.py speaks: initialize gives a session id. */
async function fakeEngine(input: string | URL | Request, init: RequestInit = {}): Promise<Response> {
  const url = String(input instanceof Request ? input.url : input)
  const method = (init.method ?? 'GET').toUpperCase()
  const h = lower(init.headers)
  const body = init.body ? JSON.parse(String(init.body)) : null
  seen.push({ method, url, headers: h, body })
  const path = new URL(url).pathname
  if (path.startsWith('/agent/')) return new Response('{"detail": "Not part of the web demo."}', { status: 404 })
  if (path === '/hosted/agent-brief') return Response.json({ system: 'RULES', tools })
  if (path === '/videos/v1/clips') return Response.json([{ id: 7, path: 'x.mp4' }])
  if (path === '/publish/plan') {
    return Response.json({ items: [{ clip_id: 7, title: 'T', description: '', privacy: 'public', publish_at: null }], warnings: [] })
  }
  if (path === '/mcp') {
    if (method !== 'POST') return new Response(null, { status: 405 })
    if (body.method === 'initialize') {
      sessions += 1
      return Response.json(
        { jsonrpc: '2.0', id: body.id, result: { protocolVersion: '2025-06-18', capabilities: { tools: { listChanged: false } }, serverInfo: { name: 'clips-kitty', version: '2.1.0' } } },
        { headers: { 'mcp-session-id': `s${sessions}` } }
      )
    }
    if (h['mcp-session-id'] !== `s${sessions}` || expireNext) {
      expireNext = false
      return new Response(null, { status: 404 })
    }
    if (body.id === undefined) return new Response(null, { status: 202 })
    if (body.method === 'tools/list') return Response.json({ jsonrpc: '2.0', id: body.id, result: { tools } })
    if (body.method === 'tools/call') {
      const name = body.params.name
      const text =
        name === 'list_videos'
          ? 'v1    1 clips  done  The sample'
          : name === 'list_clips'
            ? '[7] score  91  0m10s-0m40s  The heist'
            : `${name} ok`
      return Response.json({ jsonrpc: '2.0', id: body.id, result: { content: [{ type: 'text', text }], isError: false } })
    }
    return Response.json({ jsonrpc: '2.0', id: body.id, error: { code: -32601, message: 'Unknown method' } })
  }
  return new Response('{"detail": "Not part of the web demo."}', { status: 404 })
}

globalThis.fetch = fakeEngine as typeof fetch

test('the hosted switch is on in this build', () => {
  assert.equal(hostedChat, true)
})

test('the AI Chat panel is ready while the engine has no /agent/*', async () => {
  seen.length = 0
  const s = await status()
  assert.deepEqual([s.ready, s.model, s.install], [true, 'fake-gemini', null])
  const list = await models()
  assert.equal(list.default, 'fake-gemini')
  assert.equal(list.groups.length, 1)
  assert.equal(list.groups[0].models[0].tools, true)
  // The panel's own call sites, through chatApi, go to the same place.
  assert.equal((await chatApi.agentStatus('')).ready, true)
  assert.ok(!seen.some((r) => r.url.includes('/agent/')), 'no /agent/* request')
})

test('a message runs in the page over /mcp and gives the plan card', async () => {
  seen.length = 0
  const out = await sendChat('post my clips', [], undefined, '', 'Clips Kitty Fire Kitty')
  assert.deepEqual(out.steps.map((s) => s.tool), ['list_videos', 'list_clips', 'publish_plan'])
  assert.equal(out.plan?.items[0].clip_id, 7)
  // The YouTube Shorts card: POST /publish/plan, public, no WoopSocial.
  const planned = seen.find((r) => r.url === 'https://engine.test/publish/plan')
  assert.deepEqual(planned?.body, { clip_ids: [7], privacy: 'public' })
  assert.ok(!seen.some((r) => r.url.includes('woopsocial')))
  assert.ok(!seen.some((r) => r.url.includes('/agent/')))
  const mcp = seen.filter((r) => r.url === 'https://engine.test/mcp')
  assert.ok(mcp.length >= 4, 'initialize, initialized, tools/list, tools/call')
  for (const r of mcp) {
    assert.equal(r.headers['x-firebase-appcheck'], 'fake-token')
    assert.match(r.headers['x-ck-visitor'], /^[0-9a-f]{32}$/)
  }
  // After initialize, the session id rides on every message.
  for (const r of mcp.filter((r) => r.body && (r.body as { method?: string }).method !== 'initialize')) {
    assert.ok(r.headers['mcp-session-id'], 'session id sent')
  }
})

test('the official client connects with plain initialize and sends our headers', async () => {
  seen.length = 0
  const extra = async (): Promise<Record<string, string>> => ({ 'X-Firebase-AppCheck': 'tok', 'X-CK-Visitor': 'a'.repeat(32) })
  const { mcp, tools: listed } = await connectMcp({ url: 'https://engine.test/mcp', headers: extra })
  assert.equal(mcp.kind, 'sdk')
  assert.equal(listed.length, tools.length)
  const first = seen.find((r) => r.method === 'POST')!
  assert.equal((first.body as { method: string }).method, 'initialize', 'no server/discover probe first')
  assert.equal(first.headers['x-firebase-appcheck'], 'tok')
  const res = await mcp.callTool('queue_status', {})
  assert.deepEqual(res, { text: 'queue_status ok', isError: false })
})

test('the hand-written client takes over when the official one fails, and re-opens an expired session', async () => {
  seen.length = 0
  const broken: typeof connectSdk = async () => {
    throw new Error('the client fights the server')
  }
  const { mcp, tools: listed } = await connectMcp({ url: 'https://engine.test/mcp', sdk: broken })
  assert.equal(mcp.kind, 'fallback')
  assert.equal(listed.length, tools.length)
  expireNext = true
  const before = sessions
  const res = await mcp.callTool('list_videos', {})
  assert.equal(res.text.split(/\s+/)[0], 'v1')
  assert.equal(sessions, before + 1, 'a new session after the 404')
})

test('every api request carries the hosted headers; clip links the media token', async () => {
  seen.length = 0
  setOwnerToken('owner-tok')
  await api.health().catch(() => undefined)
  const r = seen[0]
  assert.equal(r.url, 'https://engine.test/health')
  assert.equal(r.headers['x-firebase-appcheck'], 'fake-token')
  assert.equal(r.headers['x-ck-visitor'], visitorId())
  assert.equal(r.headers['x-ck-owner'], 'owner-tok')
  assert.equal(r.headers['content-type'], 'application/json')
  setOwnerToken(null)
  assert.equal(ownerToken(), null)
  assert.equal((await headers())['X-CK-Owner'], undefined)
  setMediaToken('123.abc')
  assert.equal(mediaToken(), '123.abc')
  assert.equal(api.mediaUrl(5), 'https://engine.test/media/5?t=123.abc')
})

// ---- an upload's run waits for its layout (HostedApp, through LayoutStep) ----

test('an upload does not start a run until both the upload and the layout are done', async () => {
  const { uploadRunBody } = await layoutStepModule()
  const box = { preset: 'split', order: 'cam_top' as const, cam: [0.01, 0.66, 0.17, 0.34] as [number, number, number, number], by: 'user' as const }
  const base = { name: 'gta.mp4', progress: 0.4, videoId: null, frames: { 0.3: 'data:x' }, layout: null, note: '' }
  assert.equal(uploadRunBody(null, ''), null)
  assert.equal(uploadRunBody(base, ''), null, 'still uploading, no layout')
  assert.equal(uploadRunBody({ ...base, progress: 1, videoId: 'local_1' }, ''), null, 'uploaded, boxes not placed yet')
  assert.equal(uploadRunBody({ ...base, layout: box }, ''), null, 'boxes placed, still uploading')
  const body = uploadRunBody({ ...base, progress: 1, videoId: 'local_1', layout: box }, '  the robberies  ')
  assert.deepEqual(body, {
    source: 'upload:local_1',
    options: { layout: 'gaming', gaming_layout: box, focus: 'the robberies' }
  })
  // What goes on the wire keeps the layout an object, not text.
  const wire = JSON.parse(JSON.stringify(body))
  assert.deepEqual(wire.options.gaming_layout.cam, box.cam)
})

test('a file with no frames runs with the blurred default and its one line', async () => {
  const { uploadRunBody, BLURRED, NO_FRAMES_LINE } = await layoutStepModule()
  const body = uploadRunBody({ name: 'a.mkv', progress: 1, videoId: 'local_2', frames: null, layout: BLURRED, note: NO_FRAMES_LINE }, '')
  assert.deepEqual(body?.options, { layout: 'gaming', gaming_layout: { preset: 'blurred', cam: null, by: 'user' } })
  assert.equal(NO_FRAMES_LINE, "Chrome can't show this file's frames, so the game fills the Short with no webcam.")
})

test('the sample run asks for gaming and sends no boxes', async () => {
  const { sampleRunBody } = await layoutStepModule()
  assert.deepEqual(sampleRunBody('gta6', ''), { source: 'sample:gta6', options: { layout: 'gaming' } })
  const withFocus = sampleRunBody('gta6', 'x'.repeat(400))
  assert.equal(withFocus.options.focus?.length, 300)
  assert.ok(!('gaming_layout' in withFocus.options))
})

void run()
