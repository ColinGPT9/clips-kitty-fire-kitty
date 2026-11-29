/** A stand-in for Gemini, for the dev server and tests only.
 *
 *  With VITE_FAKE_AI=1 in a dev build (`vite --config vite.hosted.config.mts`
 *  with the variable set), the bridge's prompts and the AI Chat panel are
 *  answered here from canned rules instead of Firebase, and the engine gets
 *  VITE_FAKE_APPCHECK_TOKEN as the App Check header (hostedFetch.ts). So the
 *  whole page can be tried on 127.0.0.1 before the Firebase project exists.
 *
 *  Never in the page the judges open: every import of this file sits behind
 *  `import.meta.env.DEV`, which is false in a build, so the bundle leaves it
 *  out, and build:hosted refuses to run with either variable set. */
import type { ChatLike, ChatResultLike, GeminiContent } from './geminiBox'
import {
  chooseCloudReason,
  type BridgeAnswer,
  type BridgePrompt,
  type DeviceStatus
} from './hybrid'
import type { ToolDeclaration } from './schema'

const BUDGET = 8000
let status: DeviceStatus = 'downloadable'

const pause = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

export async function fakeDeviceStatus(): Promise<DeviceStatus> {
  return status
}

/** A pretend download: progress in five steps, then "available". */
export async function fakeDownload(onProgress: (p: number) => void): Promise<void> {
  status = 'downloading'
  for (const p of [0, 0.25, 0.5, 0.75, 1]) {
    onProgress(p)
    await pause(200)
  }
  status = 'available'
}

/** Tests: set the pretend device. */
export function setFakeDeviceStatus(s: DeviceStatus): void {
  status = s
}

type Json = Record<string, unknown>

/** A value that fits a JSON schema. Clip picking gets a clip at the first
 *  timestamp it can find in the prompt. */
export function fakeFromSchema(schema: unknown, prompt: string, key = ''): unknown {
  const s = (schema ?? {}) as Json
  const type = Array.isArray(s.type) ? s.type.find((x) => x !== 'null') : s.type
  if (Array.isArray(s.enum) && s.enum.length) return s.enum[0]
  switch (type) {
    case 'object': {
      const out: Json = {}
      for (const [name, sub] of Object.entries((s.properties as Json) ?? {})) out[name] = fakeFromSchema(sub, prompt, name)
      return out
    }
    case 'array':
      return [fakeFromSchema(s.items, prompt, key)]
    case 'integer':
      return 0
    case 'number': {
      const at = Number((/\[(\d+(?:\.\d+)?)/.exec(prompt) ?? /(\d+(?:\.\d+)?)\s*s\b/.exec(prompt))?.[1] ?? 0)
      if (key === 'start') return at
      if (key === 'end') return at + 30
      return 80
    }
    case 'boolean':
      return false
    default:
      if (key === 'title') return 'A fake title from the stand-in Gemini'
      return `Stand-in answer (${key || 'text'})`
  }
}

/** A speech part's answer: one phrase every 5 s across the part, so a
 *  rehearsal never stalls and still has words to clip. */
export function fakeSpeech(seconds: number): { language: string; segments: { start: number; end: number; text: string }[] } {
  const total = Number.isFinite(seconds) && seconds > 0 ? seconds : 0
  const segments: { start: number; end: number; text: string }[] = []
  for (let n = 1, start = 0; start < total; n += 1, start += 5) {
    const end = Math.round(Math.min(start + 4.5, total) * 100) / 100
    if (end <= start) break
    segments.push({ start, end, text: `Fake speech part ${n} for the rehearsal.` })
  }
  return { language: 'en', segments }
}

/** A bridge prompt answered from canned rules, with a believable badge. */
export async function fakeRunPrompt(p: BridgePrompt): Promise<BridgeAnswer> {
  const started = Date.now()
  await pause(400)
  const reason = chooseCloudReason(p, true, status, BUDGET)
  let text: string
  if (p.kind === 'audio') text = JSON.stringify(fakeSpeech(Number(p.audio?.seconds ?? 0)))
  else if (p.kind === 'json') text = JSON.stringify(fakeFromSchema(p.schema ?? { type: 'object' }, p.prompt))
  else text = 'OK'
  return {
    text,
    source: reason ? 'in_cloud' : 'on_device',
    reason: reason ?? 'fits',
    model: reason ? 'fake-cloud' : 'fake-nano',
    ms: Date.now() - started
  }
}

// ---- the AI Chat panel ---------------------------------------------------------

function reply(text: string, calls: { name: string; args: Json }[] = []): ChatResultLike {
  return {
    response: {
      text: () => text,
      functionCalls: () => (calls.length ? calls : undefined)
    }
  }
}

/** A chat that knows two requests: make Shorts from the sample, and post the
 *  best clip to YouTube Shorts (publish_plan, or schedule_clips_plan where the
 *  engine offers only that). Anything else gets a plain answer. */
export function fakeStartChat(opts: {
  system: string
  declarations: ToolDeclaration[]
  history: GeminiContent[]
}): ChatLike {
  const can = new Set(opts.declarations.map((d) => d.name))
  let intent: 'sample' | 'post' | '' = ''
  let step = 0
  return {
    async sendMessage(request) {
      await pause(150)
      if (typeof request === 'string') {
        const text = request.toLowerCase()
        step = 0
        if (/post|schedule|upload/.test(text) && can.has('list_videos')) {
          intent = 'post'
          return reply('', [{ name: 'list_videos', args: {} }])
        }
        if (/animation|hyperframes/.test(text)) {
          intent = ''
          return reply('The web demo has no animations. They are in the Clips Kitty desktop app.')
        }
        if (/sample|make shorts|clip/.test(text) && can.has('queue_video')) {
          intent = 'sample'
          const focus = /about (.+)$/.exec(request)?.[1]?.trim() ?? ''
          return reply('', [{ name: 'queue_video', args: { url: 'sample:gta6', ...(focus ? { focus } : {}) } }])
        }
        intent = ''
        return reply('This is the stand-in Gemini. Ask me to make Shorts from the sample, or to post your clips.')
      }
      // A tool's answer came back.
      step += 1
      const results = (request as { functionResponse?: { name: string; response: { result?: string } } }[])
        .map((part) => part.functionResponse)
        .filter(Boolean)
      const first = results[0]
      const said = String(first?.response?.result ?? '')
      if (intent === 'post' && first?.name === 'list_videos' && step === 1) {
        const video = /^(\S+)/.exec(said.trim())?.[1]
        if (video && !/^No$/.test(video) && can.has('publish_plan') && can.has('list_clips')) {
          return reply('', [{ name: 'list_clips', args: { video_id: video } }])
        }
        if (video && !/^No$/.test(video) && can.has('schedule_clips_plan')) {
          return reply('', [{ name: 'schedule_clips_plan', args: { video_id: video, per_day: 5 } }])
        }
        return reply('There are no finished videos to post yet.')
      }
      if (intent === 'post' && first?.name === 'list_clips' && step === 2) {
        // The best clip, the first line of list_clips ("[12] score 91 ...").
        const best = /\[(\d+)\]/.exec(said)?.[1]
        if (best) return reply('', [{ name: 'publish_plan', args: { clip_ids: [Number(best)] } }])
        return reply('There are no finished clips to post yet.')
      }
      if (intent === 'sample') {
        // Say what the tool said when it did not queue (the real Gemini would).
        if (/not queued|not answering|^error/i.test(said) || !/queued/i.test(said)) return reply(said || 'Done.')
        return reply('I queued the sample. The clips show here when they are ready.')
      }
      if (intent === 'post') return reply('Here is the plan for YouTube Shorts. Nothing is posted until the owner presses the button.')
      return reply('Done.')
    }
  }
}
