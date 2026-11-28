// env: {}
/** The AI Chat loop with a fake Gemini and a fake MCP server: tool calls,
 *  the posting rules, the plan card's shaping, the turn limit. */
import assert from 'node:assert/strict'
import {
  HUMAN_ONLY,
  MAX_TURNS,
  NEEDS_CLICK,
  NO_ANSWER,
  NOT_IN_DEMO,
  runBox,
  spacing,
  TOO_MANY_STEPS,
  TOOL_OUTPUT_LIMIT,
  toGeminiHistory,
  whereNote,
  type BoxDeps,
  type ChatLike,
  type ChatResultLike,
  type GeminiContent
} from '../geminiBox'
import type { McpTool } from '../mcpClient'
import type { ToolDeclaration } from '../schema'
import tools from './toolSchemas.json'
import { run, test } from './harness'

type Call = { name: string; args: Record<string, unknown>; id?: string }

function said(text: string, calls: Call[] = []): ChatResultLike {
  return { response: { text: () => text, functionCalls: () => (calls.length ? calls : undefined) } }
}

interface World {
  deps: BoxDeps
  toolCalls: { name: string; args: Record<string, unknown> }[]
  sentToModel: unknown[]
  started: { system: string; declarations: ToolDeclaration[]; history: GeminiContent[] }[]
  json: { path: string; body: unknown }[]
}

/** `script` answers each sendMessage in turn. */
function world(
  script: ChatResultLike[],
  opts: { toolText?: (name: string) => string; fail?: string; extraTools?: McpTool[] } = {}
): World {
  const offered = [...(tools as McpTool[]), ...(opts.extraTools ?? [])]
  const w: World = { deps: undefined as unknown as BoxDeps, toolCalls: [], sentToModel: [], started: [], json: [] }
  const chat: ChatLike = {
    async sendMessage(request) {
      w.sentToModel.push(request)
      return script.shift() ?? said('out of script')
    }
  }
  w.deps = {
    model: 'gemini-3.5-flash-lite',
    brief: async () => ({ system: 'THE RULES' }),
    mcp: async () => ({
      tools: offered,
      mcp: {
        kind: 'sdk',
        listTools: async () => offered,
        callTool: async (name, args) => {
          w.toolCalls.push({ name, args })
          if (opts.fail === name) throw new Error('engine down')
          return { text: opts.toolText?.(name) ?? `${name} ok`, isError: false }
        }
      }
    }),
    startChat: (o) => {
      w.started.push(o)
      return chat
    },
    json: async <T,>(path: string, init?: RequestInit): Promise<T> => {
      w.json.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null })
      if (path.startsWith('/videos/')) return [{ id: 1, path: 'a.mp4' }, { id: 2, path: null }, { id: 3, path: 'c.mp4' }] as T
      return { provider: 'woopsocial', items: [{ clip_id: 1, title: 'A', description: '', privacy: 'public', publish_at: null }], warnings: [], platforms: ['youtube'], per_day: 5 } as T
    }
  }
  return w
}

test('the model calls tools until it can answer, as /agent/chat does', async () => {
  const w = world([
    said('', [{ name: 'list_videos', args: {} }]),
    said('', [{ name: 'list_clips', args: { video_id: 'v1' }, id: 'call-2' }]),
    said('You have 2 clips.')
  ])
  const out = await runBox(w.deps, 'my clips', [], undefined, 'Dashboard')
  assert.equal(out.reply, 'You have 2 clips.')
  assert.equal(out.model, 'gemini-3.5-flash-lite')
  assert.deepEqual(out.steps.map((s) => s.tool), ['list_videos', 'list_clips'])
  assert.equal(out.plan, null)
  assert.equal(w.sentToModel[0], 'my clips')
  // The tool result goes back as a function response, with the call's id.
  assert.deepEqual(w.sentToModel[2], [
    { functionResponse: { id: 'call-2', name: 'list_clips', response: { result: 'list_clips ok' } } }
  ])
  // The rules, then where the person is.
  assert.equal(w.started[0].system, `THE RULES\n${whereNote('Dashboard')}`)
  // Every offered tool is declared; posting tools never are.
  assert.equal(w.started[0].declarations.length, tools.length)
  for (const name of HUMAN_ONLY) assert.ok(!w.started[0].declarations.some((d) => d.name === name))
})

test('a schedule plan becomes the plan card, shaped as /agent/chat shapes it', async () => {
  const w = world([
    said('', [{ name: 'schedule_clips_plan', args: { video_id: 'v1', hashtags: ['gta6'] } }]),
    said('Here is the plan.')
  ])
  const out = await runBox(w.deps, 'post my clips', [])
  assert.equal(out.plan?.items.length, 1)
  assert.equal(out.plan?.provider, 'woopsocial')
  assert.deepEqual(w.json, [
    { path: '/videos/v1/clips', body: null },
    {
      path: '/woopsocial/batch/plan',
      body: { clip_ids: [1, 3], platforms: ['youtube'], hashtags: ['gta6'], every_hours: 0, per_day: 5, gap_hours: 1 }
    }
  ])
})

test('posting tools get NEEDS_CLICK and never reach the engine', async () => {
  const w = world([said('', [{ name: 'schedule_clips_execute', args: { clip_ids: [1] } }]), said('Press the button.')])
  const out = await runBox(w.deps, 'post them now', [])
  assert.deepEqual(w.toolCalls, [])
  assert.equal(out.steps[0].result, NEEDS_CLICK)
})

test('publish_when_done is dropped and the model told; the bar defaults fill the gaps', async () => {
  const w = world([
    said('', [{ name: 'queue_video', args: { url: 'sample:gta6', publish_when_done: true, captions: false } }]),
    said('Queued.')
  ])
  await runBox(w.deps, 'clip the sample and post it', [], { captions: true, clip_length: 'long' } as never)
  assert.deepEqual(w.toolCalls, [{ name: 'queue_video', args: { url: 'sample:gta6', captions: false, clip_length: 'long' } }])
  const back = w.sentToModel[1] as { functionResponse: { response: { result: string } } }[]
  assert.ok(back[0].functionResponse.response.result.endsWith(NEEDS_CLICK))
})

test('a tool the web demo does not offer is refused in plain words', async () => {
  const w = world([said('', [{ name: 'export_clip', args: { clip_id: 1 } }]), said('Sorry.')])
  const out = await runBox(w.deps, 'export it', [])
  assert.equal(out.steps[0].result, NOT_IN_DEMO)
  assert.deepEqual(w.toolCalls, [])
})

test('the HyperFrames tools are not offered, and a call to one is refused', async () => {
  const w = world([said('', [{ name: 'add_animation', args: { clip_id: 1, block: 'title-card' } }]), said('Sorry.')])
  const out = await runBox(w.deps, 'add a GG animation', [])
  const offered = w.started[0].declarations.map((d) => d.name)
  for (const name of ['hyperframes_catalog', 'hyperframes_guide', 'add_animation', 'remove_animations']) {
    assert.ok(!offered.includes(name), name)
  }
  assert.equal(out.steps[0].result, NOT_IN_DEMO)
  assert.deepEqual(w.toolCalls, [])
})

test('free-form arguments sent as JSON text reach the tool as objects', async () => {
  const freeForm: McpTool = {
    name: 'free_form',
    description: 'A tool with a free-form object.',
    inputSchema: { type: 'object', properties: { clip_id: { type: 'integer' }, variables: { type: 'object' } } }
  } as McpTool
  const w = world(
    [said('', [{ name: 'free_form', args: { clip_id: 4, variables: '{"name": "GG WP"}' } }]), said('Done.')],
    { extraTools: [freeForm] }
  )
  await runBox(w.deps, 'use it', [])
  assert.deepEqual(w.toolCalls[0].args, { clip_id: 4, variables: { name: 'GG WP' } })
})

test('a failing tool is news, not a crash; long results are cut', async () => {
  const w = world(
    [said('', [{ name: 'list_clips', args: {} }, { name: 'job_status', args: { job_id: 1 } }]), said('One failed.')],
    { fail: 'list_clips', toolText: () => 'z'.repeat(9000) }
  )
  const out = await runBox(w.deps, 'status', [])
  assert.match(out.steps[0].result, /^That did not work: engine down/)
  assert.equal(out.steps[1].result.length, 400)
  const back = w.sentToModel[1] as { functionResponse: { response: { result: string } } }[]
  assert.equal(back.length, 2)
  assert.equal(back[1].functionResponse.response.result.length, TOOL_OUTPUT_LIMIT)
})

test('an empty answer and a model that never stops both get plain words', async () => {
  assert.equal((await runBox(world([said('  ')]).deps, 'hi', [])).reply, NO_ANSWER)
  const loop = Array.from({ length: MAX_TURNS + 1 }, () => said('', [{ name: 'queue_status', args: {} }]))
  const w = world(loop)
  const out = await runBox(w.deps, 'go', [])
  assert.equal(out.reply, TOO_MANY_STEPS)
  assert.equal(out.steps.length, MAX_TURNS)
})

test('the words so far become alternating Gemini history', () => {
  assert.deepEqual(
    toGeminiHistory([
      { role: 'assistant', content: 'hello' },
      { role: 'user', content: 'a' },
      { role: 'user', content: 'b' },
      { role: 'assistant', content: 'c' },
      { role: 'tool', content: 'x' },
      { role: 'user', content: 'dangling' }
    ]),
    [
      { role: 'user', parts: [{ type: 'text', text: 'a\nb' }] },
      { role: 'model', parts: [{ type: 'text', text: 'c' }] }
    ]
  )
})

test('spacing matches server.mcp._spacing', () => {
  assert.deepEqual(spacing({}), { every_hours: 0, per_day: 5, gap_hours: 1 })
  assert.deepEqual(spacing({ every_hours: 24 }), { every_hours: 24 })
  assert.deepEqual(spacing({ per_day: 3, gap_hours: 2 }), { every_hours: 0, per_day: 3, gap_hours: 2 })
})

void run()
