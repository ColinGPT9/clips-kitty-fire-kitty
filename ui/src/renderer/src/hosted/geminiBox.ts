/** The AI Chat panel on the web: cloud Gemini function calling over Clips
 *  Kitty's own MCP server (design section 3, "The loop in the page").
 *
 *  A port of run_cloud (server/agent.py), with the same answer shape as
 *  /agent/chat, `{reply, steps, plan, model}`, so components/Assistant.tsx
 *  shows it as it shows the desktop box's:
 *  - the rules come from the engine (GET /hosted/agent-brief: agent.py's
 *    SYSTEM, the time line and the web demo's note), single-sourced in Python;
 *  - the tools are the MCP server's own tools/list (the engine offers only
 *    the web demo's), converted with toolDeclarations;
 *  - an ONLY_IN_CLOUD model: tools must never go to the device, which would
 *    drop them in silence, and function calling is cloud-only anyway;
 *  - up to 8 turns; each tool result goes back cut to 4,000 characters;
 *  - posting is never the model's: the HUMAN_ONLY tools get NEEDS_CLICK, and
 *    publish_when_done is dropped, as agent.guarded_call does;
 *  - a publish_plan result becomes the plan card for YouTube Shorts: the
 *    page asks POST /publish/plan for the items, and the owner's click on the
 *    card uploads them straight to YouTube with YouTube's own API
 *    (hosted/youtubePost.ts). A schedule_clips_plan result still becomes the
 *    other platforms' card, through POST /woopsocial/batch/plan, as
 *    /agent/chat does (server/api.py, agent_chat's call_tool). A plan posts
 *    nothing.
 *
 *  The loop is runBox(deps, ...), so tests drive it with a fake model and a
 *  fake MCP server. */
import { getGenerativeModel, InferenceMode, type FunctionDeclaration } from 'firebase/ai'
import type { JobOptions, PublishPlanItem } from '../lib/types'
import { firebaseReady } from './firebase'
import { hostedJson } from './hostedFetch'
import { dropPageMcp, pageMcp, type McpLike, type McpTool } from './mcpClient'
import { decodeJsonArgs, toolDeclarations, type ToolDeclaration } from './schema'

// The same numbers and words as server/agent.py (tests compare them).
export const MAX_TURNS = 8
export const TOOL_OUTPUT_LIMIT = 4000
export const STEP_RESULT_LIMIT = 400
export const NO_ANSWER = "The model didn't answer that time. Try again, or ask for one thing at a time."
export const TOO_MANY_STEPS =
  'I could not finish that in a reasonable number of steps. Try asking for one thing at a time.'
export const HUMAN_ONLY = new Set(['publish_plan_execute', 'schedule_clips_execute', 'uploadpost_publish'])
export const DEFERRED_PUBLISH = 'publish_when_done'
export const NEEDS_CLICK =
  "Not done: posting needs the person's click on the plan card in the app. " +
  'Call publish_plan (YouTube) or schedule_clips_plan (other platforms) so the ' +
  'card shows, and tell them to press its button. If the clips are still being ' +
  'made, tell them to ask again once they are done.'
export const NOT_IN_DEMO = 'That is not part of the web demo.'
/** server/woopsocial_service.py DEFAULT_PER_DAY */
export const DEFAULT_PER_DAY = 5

export interface BoxStep {
  tool: string
  arguments: Record<string, unknown>
  result: string
}

export interface BoxPlan {
  items: PublishPlanItem[]
  warnings: string[]
  [key: string]: unknown
}

export interface BoxAnswer {
  reply: string
  model: string
  steps: BoxStep[]
  plan: BoxPlan | null
}

export interface Brief {
  system: string
  tools?: McpTool[]
}

interface FunctionCallLike {
  id?: string
  name: string
  args: object
}

export interface ChatResultLike {
  response: { text(): string; functionCalls(): FunctionCallLike[] | undefined }
}

export interface ChatLike {
  sendMessage(request: string | unknown[]): Promise<ChatResultLike>
}

export interface HistoryTurn {
  role: string
  content: string
}

export interface BoxDeps {
  model: string
  brief(): Promise<Brief>
  mcp(): Promise<{ mcp: McpLike; tools: McpTool[] }>
  startChat(opts: { system: string; declarations: ToolDeclaration[]; history: GeminiContent[] }): ChatLike
  /** JSON from the engine (the plan's own calls). */
  json<T>(path: string, init?: RequestInit): Promise<T>
}

export interface GeminiContent {
  role: 'user' | 'model'
  parts: { type: 'text'; text: string }[]
}

/** agent.where_note, in the page. */
export function whereNote(context: string): string {
  const c = String(context ?? '').split(/\s+/).filter(Boolean).join(' ').slice(0, 300)
  if (!c) return ''
  return (
    `Where the person is in the app right now: ${c}. When they say ` +
    "'this clip' or 'this video' without an id, they mean that one."
  )
}

/** The words so far as Gemini history: user and model turns only, starting
 *  with the person, with two turns in a row from one side joined (Gemini
 *  wants them to alternate). */
export function toGeminiHistory(history: HistoryTurn[]): GeminiContent[] {
  const out: GeminiContent[] = []
  for (const turn of history ?? []) {
    if (turn.role !== 'user' && turn.role !== 'assistant') continue
    const text = String(turn.content ?? '').trim()
    if (!text) continue
    const role = turn.role === 'user' ? 'user' : 'model'
    if (!out.length && role === 'model') continue
    const last = out[out.length - 1]
    if (last && last.role === role) last.parts[0].text += `\n${text}`
    else out.push({ role, parts: [{ type: 'text', text }] })
  }
  // The new message is the person's, so the history ends with the model.
  if (out.length && out[out.length - 1].role === 'user') out.pop()
  return out
}

/** agent.with_defaults: the Generate bar's settings where the model said
 *  nothing, never publish_when_done. */
export function withDefaults(args: Record<string, unknown>, defaults: JobOptions | undefined): Record<string, unknown> {
  for (const [key, value] of Object.entries(defaults ?? {})) {
    if (key !== DEFERRED_PUBLISH && !(key in args) && value !== undefined) args[key] = value
  }
  return args
}

/** server.mcp._spacing */
export function spacing(args: Record<string, unknown>): Record<string, number> {
  const everyHours = Number(args.every_hours) || 0
  let perDay = Math.trunc(Number(args.per_day) || 0)
  if (!everyHours && !perDay) perDay = DEFAULT_PER_DAY
  const out: Record<string, number> = { every_hours: everyHours }
  if (perDay) {
    out.per_day = perDay
    out.gap_hours = Number(args.gap_hours) || 1
  }
  return out
}

/** The plan card's items for a schedule_clips_plan call, as /agent/chat
 *  makes them. Null when they can't be had (the card just doesn't show). */
export async function schedulePlan(deps: BoxDeps, args: Record<string, unknown>): Promise<BoxPlan | null> {
  try {
    let clipIds = Array.isArray(args.clip_ids) ? (args.clip_ids as number[]) : []
    if (!clipIds.length && args.video_id) {
      const clips = await deps.json<{ id: number; path?: string | null }[]>(
        `/videos/${encodeURIComponent(String(args.video_id))}/clips`
      )
      clipIds = (clips ?? []).filter((c) => c.path).map((c) => c.id)
    }
    const plan = await deps.json<BoxPlan>('/woopsocial/batch/plan', {
      method: 'POST',
      body: JSON.stringify({
        clip_ids: clipIds,
        platforms: (args.platforms as string[] | undefined)?.length ? args.platforms : ['youtube'],
        hashtags: (args.hashtags as string[] | undefined) ?? [],
        ...spacing(args),
        ...(args.start_at ? { start_at: args.start_at } : {})
      })
    })
    return plan && Array.isArray(plan.items) ? { ...plan, warnings: plan.warnings ?? [] } : null
  } catch {
    return null
  }
}

/** The engine's plain words when YouTube can't take an upload yet. */
export const YOUTUBE_NOTICE = /(Connect YouTube first|Sign in again)[^\n]*/

/** The plan card's items for a publish_plan call: YouTube Shorts, uploaded
 *  with YouTube's own API on the owner's click, public and right away (the
 *  web version's publish_plan takes only clip_ids; the privacy is still sent,
 *  so it is never left to a default). Null when the plan can't be had (the
 *  card just doesn't show). */
export async function publishPlan(deps: BoxDeps, args: Record<string, unknown>): Promise<BoxPlan | null> {
  try {
    const clipIds = (Array.isArray(args.clip_ids) ? args.clip_ids : [])
      .map((id) => Number(id))
      .filter((id) => Number.isInteger(id) && id > 0)
    if (!clipIds.length) return null
    const plan = await deps.json<BoxPlan>('/publish/plan', {
      method: 'POST',
      body: JSON.stringify({ clip_ids: clipIds, privacy: 'public' })
    })
    if (!plan || !Array.isArray(plan.items)) return null
    return { ...plan, warnings: plan.warnings ?? [] }
  } catch {
    return null
  }
}

function errorText(e: unknown): string {
  return (e instanceof Error ? e.message : String(e)).replace(/^Error:\s*/, '')
}

/** One exchange: Gemini calls tools until it can answer. */
export async function runBox(
  deps: BoxDeps,
  message: string,
  history: HistoryTurn[],
  defaults?: JobOptions,
  where = ''
): Promise<BoxAnswer> {
  const [brief, conn] = await Promise.all([deps.brief(), deps.mcp()])
  const tools = conn.tools.length ? conn.tools : (brief.tools ?? [])
  const offered = new Set(tools.map((t) => t.name))
  const { declarations, jsonPaths } = toolDeclarations(tools.filter((t) => !HUMAN_ONLY.has(t.name)))
  const system = [brief.system, whereNote(where)].filter(Boolean).join('\n')
  const chat = deps.startChat({ system, declarations, history: toGeminiHistory(history) })

  const steps: BoxStep[] = []
  let plan: BoxPlan | null = null
  let notice = ''
  const withNotice = (reply: string): string =>
    notice && !reply.includes(notice.slice(0, 24)) ? `${reply}\n${notice}` : reply
  let result = await chat.sendMessage(message)

  for (let turn = 0; turn < MAX_TURNS; turn++) {
    const calls = result.response.functionCalls() ?? []
    if (!calls.length) {
      let text = ''
      try {
        text = result.response.text().trim()
      } catch {
        /* blocked: the plain "didn't answer" */
      }
      return { reply: withNotice(text || NO_ANSWER), steps, plan, model: deps.model }
    }

    const parts: unknown[] = []
    for (const call of calls) {
      const name = call.name
      let args = decodeJsonArgs({ ...((call.args as Record<string, unknown>) ?? {}) }, jsonPaths[name])
      let text: string
      if (HUMAN_ONLY.has(name)) {
        text = NEEDS_CLICK
      } else if (!offered.has(name)) {
        text = NOT_IN_DEMO
      } else {
        const dropped = DEFERRED_PUBLISH in args
        if (dropped) {
          args = { ...args }
          delete args[DEFERRED_PUBLISH]
        }
        if (name === 'queue_video' || name === 'queue_local_file') withDefaults(args, defaults)
        try {
          const out = await conn.mcp.callTool(name, args)
          text = out.text || (out.isError ? 'That did not work.' : 'Done.')
          if (name === 'schedule_clips_plan' && !out.isError) {
            const made = await schedulePlan(deps, args)
            if (made) plan = made
          }
          if (name === 'publish_plan') {
            // "Connect YouTube first" or "Sign in again" always reaches the
            // person, whatever the model makes of it.
            const said = YOUTUBE_NOTICE.exec(text)
            if (said) notice = said[0].trim()
            else if (!out.isError) {
              const made = await publishPlan(deps, args)
              if (made) plan = made
            }
          }
        } catch (e) {
          dropPageMcp()
          text = `That did not work: ${errorText(e)}`
        }
        if (dropped) text = `${text}\n${NEEDS_CLICK}`
      }
      steps.push({ tool: name, arguments: args, result: text.slice(0, STEP_RESULT_LIMIT) })
      parts.push({
        functionResponse: {
          ...(call.id ? { id: call.id } : {}),
          name,
          response: { result: text.slice(0, TOOL_OUTPUT_LIMIT) }
        }
      })
    }
    result = await chat.sendMessage(parts)
  }
  return { reply: withNotice(TOO_MANY_STEPS), steps, plan, model: deps.model }
}

// ---- the real parts ----------------------------------------------------------------

/** The box's model and its readiness, for lib/chatTransport's status(). */
export async function boxModel(): Promise<string> {
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') return 'fake-gemini'
  return (await firebaseReady()).settings.box_model
}

/** One AI Chat message on the web. */
export async function sendBoxMessage(
  message: string,
  history: HistoryTurn[],
  defaults?: JobOptions,
  where = ''
): Promise<BoxAnswer> {
  const brief = (): Promise<Brief> => hostedJson<Brief>('/hosted/agent-brief')
  const base = { brief, mcp: pageMcp, json: hostedJson }
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') {
    const { fakeStartChat } = await import('./fakeAi')
    return runBox({ ...base, model: 'fake-gemini', startChat: fakeStartChat }, message, history, defaults, where)
  }
  const { ai, settings } = await firebaseReady()
  return runBox(
    {
      ...base,
      model: settings.box_model,
      startChat: ({ system, declarations, history: past }) =>
        getGenerativeModel(ai, {
          mode: InferenceMode.ONLY_IN_CLOUD,
          inCloudParams: {
            model: settings.box_model,
            systemInstruction: system,
            ...(declarations.length
              ? { tools: [{ functionDeclarations: declarations as FunctionDeclaration[] }] }
              : {})
          }
        }).startChat({ history: past }) as unknown as ChatLike
    },
    message,
    history,
    defaults,
    where
  )
}
