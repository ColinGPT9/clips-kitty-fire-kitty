/** Clips Kitty Fire Kitty's page: how it reads the engine's replies. Plain
 *  functions with no React, so ui/scripts/test-hosted.mjs can test them
 *  against the engine's real reply shapes (hosted/session.py, hosted/owner.py,
 *  GET /jobs/{id}). */

export interface Sample {
  name: string
  title: string
  credit_text: string
  credit_url: string
  licence: string
}

export interface HostedSession {
  owner: boolean
  mediaToken: string
  /** The visitor's queued or running job, whoever started it (the page or
   *  AI Chat). null when nothing is waiting. */
  activeJobId: number | null
  /** 1 = next. null when the visitor has nothing waiting. */
  position: number | null
  etaMinutes: number | null
  samples: Sample[]
  publicVideoIds: string[]
  sourceUrl: string
  maxUploadMb: number
  maxUploadMinutes: number
}

export const DEFAULT_MAX_MB = 500
export const DEFAULT_MAX_MIN = 10

function num(v: unknown): number | null {
  const n = typeof v === 'string' && v.trim() !== '' ? Number(v) : v
  return typeof n === 'number' && Number.isFinite(n) ? n : null
}

function str(v: unknown): string {
  return typeof v === 'string' ? v : ''
}

/** GET /hosted/session (hosted/session.py). Missing fields get safe values. */
export function readSession(raw: unknown): HostedSession {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const queue = (r.queue && typeof r.queue === 'object' ? r.queue : {}) as Record<string, unknown>
  const limits = (r.limits && typeof r.limits === 'object' ? r.limits : {}) as Record<string, unknown>
  const samples = Array.isArray(r.samples) ? r.samples : []
  return {
    owner: r.owner === true,
    mediaToken: str(r.media_token),
    activeJobId: num(queue.job_id),
    position: num(queue.position ?? r.queue_position ?? r.position),
    etaMinutes: num(queue.eta_minutes ?? r.eta_minutes ?? queue.minutes),
    samples: samples
      .filter((s): s is Record<string, unknown> => !!s && typeof s === 'object')
      .map((s) => ({
        name: str(s.name),
        title: str(s.title),
        credit_text: str(s.credit_text),
        credit_url: str(s.credit_url),
        licence: str(s.licence) || 'CC BY'
      }))
      .filter((s) => s.name),
    publicVideoIds: (Array.isArray(r.public_video_ids) ? r.public_video_ids : []).filter(
      (v): v is string => typeof v === 'string'
    ),
    sourceUrl: str(r.source_url) || str(r.source),
    maxUploadMb: num(limits.upload_max_mb ?? limits.upload_mb ?? limits.max_upload_mb) ?? DEFAULT_MAX_MB,
    maxUploadMinutes:
      num(limits.upload_max_minutes ?? limits.upload_minutes ?? limits.max_upload_minutes) ?? DEFAULT_MAX_MIN
  }
}

/** POST /hosted/owner answers {owner_token, expires_in} (hosted/owner.py).
 *  The token, or '' when the reply has none. */
export function readOwnerToken(raw: unknown): string {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  return str(r.owner_token) || str(r.token)
}

/** A run the engine stopped on purpose (the page was closed, see
 *  hosted/bridge.py PAGE_GONE) says "Stopped: ...". It is not a failure. */
export function isStopped(status: string, error: string): boolean {
  return status === 'cancelled' || /^stopped\b/i.test((error || '').trim())
}

export interface RunProgress {
  label: string
  /** 0 to 100, or null when the engine gave no number. */
  percent: number | null
  etaSeconds: number | null
}

/** The `progress` block on GET /jobs/{id} while a run is running
 *  (server/jobs.py progress_snapshot: stage, label, percent, eta_seconds), or
 *  null when the reply has none. */
export function readProgress(raw: unknown): RunProgress | null {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const p = r.progress
  if (!p || typeof p !== 'object') return null
  const q = p as Record<string, unknown>
  const pct = num(q.percent)
  const eta = num(q.eta_seconds)
  return {
    label: str(q.label) || str(q.stage),
    percent: pct === null ? null : Math.max(0, Math.min(100, Math.round(pct))),
    etaSeconds: eta === null || eta < 0 ? null : Math.round(eta)
  }
}

/** The video a job is for: GET /jobs/{id} carries the jobs table's
 *  video_id. '' when it does not. */
export function jobVideoId(raw: unknown): string {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  return str(r.video_id)
}
