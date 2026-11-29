/** Clips Kitty Fire Kitty: start a run from AI Chat.
 *
 *  In the web page's AI Chat dock the person attaches an MP4 and types a
 *  request such as "Clip this video, the robberies". Sending it starts the
 *  same flow as Make Shorts > Upload a video (HostedApp): the upload with its
 *  progress, the gaming layout picker, then Use this layout starts the run,
 *  with the typed request as the run's focus text.
 *
 *  The dock (components/Assistant.tsx, behind hostedChat) hands the file to
 *  the page through this module, and the page writes short status lines back
 *  into the conversation (lib/assistantChat). The desktop app never imports
 *  it. No React here, so the tests run it under plain Node. */
import { chatState, updateChat } from '../lib/assistantChat'

/** What the dock sends: the file and the typed words. */
export interface ChatRunRequest {
  file: File
  text: string
}

type Handler = (req: ChatRunRequest) => void

let handler: Handler | null = null

/** The page takes the dock's requests (HostedApp, while it is ready). */
export function onChatRun(h: Handler): () => void {
  handler = h
  return () => {
    if (handler === h) handler = null
  }
}

/** The dock's send with a file. False when no page is there to take it. */
export function requestChatRun(req: ChatRunRequest): boolean {
  if (!handler) return false
  handler(req)
  return true
}

// "Clip this video" and the like say what to do, not what about: they are
// taken off the front, and what is left is the focus.
const LEAD =
  /^\s*(?:please\s+)?(?:can you\s+|could you\s+)?(?:clip|cut|make\s+(?:shorts|clips)\s+(?:from|of|out\s+of)|make\s+(?:shorts|clips)|turn)\s+(?:this|my|the)?\s*(?:video|mp4|file|upload|clip|vod|stream)?\b(?:\s+(?:in)?to\s+shorts)?/i
const JOINER = /^[\s,.:;!?\-]*(?:(?:and\s+)?(?:about|on|of|for|with|focus(?:ing)?\s+on|show(?:ing)?)\s+)?/i

/** The run's focus text from the typed request. "Clip this video" alone, or
 *  nothing typed, means no focus (an empty string). */
export function focusFromRequest(text: string): string {
  const words = String(text ?? '').replace(/\s+/g, ' ').trim()
  if (!words) return ''
  const lead = LEAD.exec(words)
  if (!lead) return words.slice(0, 300)
  const rest = words.slice(lead[0].length).replace(JOINER, '').replace(/[\s.!]+$/, '').trim()
  return rest.slice(0, 300)
}

/** "Made 4 Shorts from a 12-minute video." (one Short reads "1 Short"). */
export function madeLine(shorts: number, minutes: number): string {
  const n = Math.max(0, Math.round(shorts))
  const m = Math.max(1, Math.round(minutes))
  return `Made ${n} ${n === 1 ? 'Short' : 'Shorts'} from a ${m}-minute video.`
}

/** "Uploading clip.mp4… 42%" while it goes up. */
export function uploadLine(name: string, progress: number): string {
  return `Uploading ${name}… ${Math.round(Math.max(0, Math.min(1, progress)) * 100)}%`
}

/** One status line in AI Chat, written again in place under the same id
 *  (the upload's percent climbs on one line, not fifty). */
export function sayRunStatus(id: string, text: string): void {
  updateChat((now) => {
    const at = now.turns.findIndex((turn) => turn.runStatus === id)
    if (at < 0) return { turns: [...now.turns, { role: 'assistant', text, runStatus: id }] }
    if (now.turns[at].text === text) return {}
    const turns = now.turns.slice()
    turns[at] = { ...turns[at], text }
    return { turns }
  })
}

/** The status lines so far, for tests. */
export function runStatusLines(): string[] {
  return chatState()
    .turns.filter((turn) => turn.runStatus)
    .map((turn) => turn.text)
}
