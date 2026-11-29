/** Posting the plan card's clips to YouTube Shorts on the web, with
 *  YouTube's own upload (the YouTube Data API's videos.insert, run by the
 *  engine). Only the owner's click gets here: the button is off for visitors,
 *  POST /publish/plan/execute needs the owner token (X-CK-Owner, which
 *  hostedJson sends once the owner unlocked), and publish_plan_execute stays
 *  in HUMAN_ONLY, so the model can never call it.
 *
 *  - youtubeReadiness: GET /youtube/status, for "Connect YouTube first";
 *  - postPlan: POST /publish/plan/execute, then GET /clips/{id}/publish for
 *    each clip until its upload is in, with the Short's link and the privacy
 *    YouTube actually applied (read back by the engine);
 *  - a small store, so the progress outlives the panel being closed.
 *
 *  No React and no Firebase here, so tests run it under Node with fakes. */
import type { PublishPlanItem } from '../lib/types'

/** Plain words the card shows. */
export const CONNECT_FIRST = 'Connect YouTube first.'
export const SIGN_IN_AGAIN = 'Sign in again: the YouTube sign-in expires after 7 days in Testing mode.'
export const QUOTA_USED = "Today's YouTube upload limit is used up. It resets at midnight Pacific time."
export const STOPPED = 'The upload stopped before it finished. Ask AI Chat how the upload went, or try again.'
export const STILL_GOING = 'Still uploading. Ask AI Chat how the upload is going.'

/** How often and how long the card watches an upload. */
export const POLL_MS = 3000
export const POLL_LIMIT = 200
/** The most the engine posts in one click (POST /publish/plan/execute). */
export const MAX_ITEMS = 10

export type Json = <T>(path: string, init?: RequestInit) => Promise<T>

export interface UploadRow {
  clip_id: number
  title: string
  state: 'starting' | 'uploading' | 'done' | 'failed'
  /** The privacy YouTube applied, as the engine read it back. */
  privacy: string
  url: string
  note: string
}

/** GET /youtube/status. `ready` and `message` are the hosted engine's own
 *  (contract.md): whether a click would upload now, and why not. */
interface StatusLike {
  enabled?: boolean
  connected?: boolean
  quota?: { remaining?: number }
  ready?: boolean
  message?: string
}

interface UploadLike {
  youtube_id?: string
  uploaded_at?: string
  privacy?: string
  actual_privacy?: string
  publish_at?: string
  state?: string
  error?: string
}

interface JobLike {
  status?: string
  error?: string
}

interface ClipPublish {
  upload: UploadLike | null
  job: JobLike | null
  /** The clip's newest publish job, finished or not (status, error,
   *  youtube_id, updated_at), so a failure shows once `job` is null. */
  last_job?: JobLike | null
}

/** An engine reason in the words the web page uses (it has no Settings). */
export function plainReason(text: string): string {
  const t = String(text ?? '').trim()
  // The hosted engine's own words already say it plainly.
  if (/^(Connect YouTube first|Sign in again|Today's .*YouTube uploads?)/.test(t)) return t
  if (/not connected|connect (a |your )?(youtube|channel)|no channel is connected|switched off|not part of the web demo/i.test(t)) {
    return CONNECT_FIRST
  }
  if (/sign-in (has )?expired|connection has expired|invalid_grant|revoked|reconnect|sign in again/i.test(t)) return SIGN_IN_AGAIN
  if (/quota|uploads left|upload limit|allowance/i.test(t)) return QUOTA_USED
  return t
}

/** Whether the owner can post now; a note when not. */
export async function youtubeReadiness(json: Json): Promise<{ ready: boolean; note: string }> {
  try {
    const s = await json<StatusLike>('/youtube/status')
    if (typeof s?.ready === 'boolean') {
      return s.ready ? { ready: true, note: '' } : { ready: false, note: plainReason(s.message || CONNECT_FIRST) }
    }
    if (!s?.enabled || s.connected === false) return { ready: false, note: CONNECT_FIRST }
    if (s.quota && typeof s.quota.remaining === 'number' && s.quota.remaining <= 0) {
      return { ready: false, note: QUOTA_USED }
    }
    return { ready: true, note: '' }
  } catch (e) {
    const reason = plainReason(e instanceof Error ? e.message : String(e))
    return { ready: false, note: /^(Connect YouTube first|Sign in again)/.test(reason) ? reason : CONNECT_FIRST }
  }
}

/** A YouTube Short's link. Video ids are 11 characters of [A-Za-z0-9_-]. */
export function shortUrl(youtubeId: string): string {
  return /^[A-Za-z0-9_-]{6,20}$/.test(String(youtubeId ?? '')) ? `https://www.youtube.com/shorts/${youtubeId}` : ''
}

// ---- the progress store ---------------------------------------------------------

let rows: UploadRow[] = []
const listeners = new Set<() => void>()

export function uploadRows(): UploadRow[] {
  return rows
}

export function subscribeUploads(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function setUploadRows(next: UploadRow[]): void {
  rows = next
  for (const listener of [...listeners]) listener()
}

function patchRow(clipId: number, change: Partial<UploadRow>): void {
  setUploadRows(rows.map((r) => (r.clip_id === clipId ? { ...r, ...change } : r)))
}

// ---- posting ----------------------------------------------------------------------

export interface PostDeps {
  json: Json
  sleep?: (ms: number) => Promise<void>
}

const wait = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms))

function errorText(e: unknown): string {
  return (e instanceof Error ? e.message : String(e)).replace(/^Error:\s*/, '')
}

/** Read a clip's publish state; null when it can't be read this time. */
async function clipPublish(json: Json, clipId: number): Promise<ClipPublish | null> {
  try {
    return await json<ClipPublish>(`/clips/${clipId}/publish`)
  } catch {
    return null
  }
}

function sameUpload(a: UploadLike | null | undefined, b: UploadLike | null | undefined): boolean {
  if (!a || !b) return !a && !b
  return a.youtube_id === b.youtube_id && a.uploaded_at === b.uploaded_at
}

/** What a finished upload row says, for the card. */
function finished(upload: UploadLike): Partial<UploadRow> {
  const privacy = String(upload.actual_privacy || upload.privacy || '')
  const url = shortUrl(String(upload.youtube_id ?? ''))
  if (upload.state === 'rejected' || upload.state === 'failed') {
    return { state: 'failed', privacy, url, note: String(upload.error || 'YouTube did not take this video.') }
  }
  let note = ''
  if (upload.state === 'locked_private') note = 'YouTube kept this one private.'
  else if (upload.publish_at) note = `Private until ${upload.publish_at}, then YouTube makes it public.`
  return { state: 'done', privacy, url, note }
}

/** The owner's click: post the plan's clips to YouTube Shorts and watch them
 *  go up. Resolves with a one-line summary once every clip is in, failed, or
 *  the watch ran out; the rows update on the way. Throws the engine's reason
 *  when the whole request was refused (not the owner, not connected). */
export async function postPlan(deps: PostDeps, planned: PublishPlanItem[]): Promise<string> {
  const sleep = deps.sleep ?? wait
  // The engine takes at most MAX_ITEMS in one click (and as many an hour).
  const items = planned.slice(0, MAX_ITEMS)
  const left = planned.length - items.length
  // What each clip's upload row was before, so a new upload is told apart
  // from one already on YouTube.
  const before = new Map<number, UploadLike | null>()
  for (const item of items) before.set(item.clip_id, (await clipPublish(deps.json, item.clip_id))?.upload ?? null)

  setUploadRows(
    items.map((item) => ({
      clip_id: item.clip_id,
      title: item.title,
      state: 'starting',
      privacy: item.privacy || 'public',
      url: '',
      note: ''
    }))
  )
  let res: { started: { clip_id: number }[]; skipped: { clip_id: number; reason: string }[] }
  try {
    res = await deps.json('/publish/plan/execute', {
      method: 'POST',
      body: JSON.stringify({
        items: items.map((item) => ({
          clip_id: item.clip_id,
          title: item.title,
          // Always explicit: public unless the plan said otherwise.
          privacy: item.privacy || 'public',
          publish_at: item.publish_at || null
        }))
      })
    })
  } catch (e) {
    const reason = plainReason(errorText(e))
    setUploadRows(rows.map((r) => ({ ...r, state: 'failed', note: reason })))
    throw new Error(reason)
  }

  const started = new Set((res.started ?? []).map((s) => s.clip_id))
  for (const row of res.skipped ?? []) patchRow(row.clip_id, { state: 'failed', note: plainReason(row.reason) })
  for (const id of started) patchRow(id, { state: 'uploading' })

  const open = new Set(started)
  for (let i = 0; i < POLL_LIMIT && open.size; i++) {
    await sleep(POLL_MS)
    for (const id of [...open]) {
      const now = await clipPublish(deps.json, id)
      if (!now) continue
      if (now.job && (now.job.status === 'queued' || now.job.status === 'running')) continue
      if (now.upload && now.upload.youtube_id && !sameUpload(now.upload, before.get(id))) {
        patchRow(id, finished(now.upload))
        open.delete(id)
        continue
      }
      if (!now.job) {
        const last = now.last_job
        patchRow(id, { state: 'failed', note: last?.error ? plainReason(last.error) : STOPPED })
        open.delete(id)
      }
    }
  }
  for (const id of open) patchRow(id, { note: STILL_GOING })

  const done = rows.filter((r) => r.state === 'done').length
  const failed = rows.filter((r) => r.state === 'failed').length
  const parts = [`Posted ${done} to YouTube Shorts.`]
  if (failed) parts.push(`${failed} did not post.`)
  if (open.size) parts.push(`${open.size} still uploading.`)
  if (left) parts.push(`${left} more wait: the web version posts ${MAX_ITEMS} at a time.`)
  return parts.join(' ')
}
