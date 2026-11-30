import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import AssistantPanel, { PanelToggle } from '../components/AssistantPanel'
import ClipCard from '../components/ClipCard'
import { api } from '../lib/api'
import { panelState, setPanelMode, subscribePanel, MODE_KEY } from '../lib/assistantPanel'
import { t } from '../lib/i18n'
import type { Clip, Job } from '../lib/types'
import ActivityList from './ActivityList'
import { startBridgeLoop } from './bridgeLoop'
import { focusFromRequest, madeLine, onChatRun, sayRunStatus, uploadLine, type ChatRunRequest } from './chatRun'
import { firebaseConfigured, firebaseReady } from './firebase'
import GeminiPanel from './GeminiPanel'
import { engineUrl, headers, hostedFetch, mediaToken, ownerToken, setMediaToken } from './hostedFetch'
import OwnerUnlock from './OwnerUnlock'
import {
  DEFAULT_MAX_MB,
  DEFAULT_MAX_MIN,
  isStopped,
  jobVideoId,
  readProgress,
  readSession,
  type HostedSession,
  type RunProgress,
  type Sample
} from './pageState'
import kittyHead from './brand/clips-kitty-fire-kitty-head.png'
import kittyFull from './brand/clips-kitty-fire-kitty-full.png'
import LayoutStep, {
  BLURRED,
  grabFrames,
  layoutName,
  NO_FRAMES_LINE,
  sampleRunBody,
  uploadRunBody,
  type PendingUpload,
  type RunBody
} from './LayoutStep'

// ---- the engine's replies, read defensively (pageState.ts) ---------------------

/** A media token is `<visitor>.<exp>.<mac>`. Swap it only for another
 *  visitor or when under 30 minutes are left. */
function needsNewMediaToken(current: string, next: string): boolean {
  if (!current) return true
  const [visitor, exp] = current.split('.')
  if (visitor !== next.split('.')[0]) return true
  return Number(exp || 0) * 1000 - Date.now() < 30 * 60 * 1000
}

/** A plain message from an engine reply ({detail} from FastAPI). */
async function problem(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail) return body.detail
  } catch {
    /* not JSON */
  }
  return fallback
}

// ---- a run started from AI Chat (chatRun.ts) ----------------------------------

/** One run asked for in AI Chat: which upload it is, the video's length for
 *  the last line, and the job once it started. Its status lines go to AI Chat. */
interface ChatFlow {
  id: number
  seq: number
  minutes: number | null
  videoId: string
  jobId: number | null
  pct: number
  reported: boolean
}

// ---- the visitor's own run, remembered across reloads ------------------------

interface MyRun {
  jobId: number
  videoId: string
}
const RUN_KEY = 'clipsKittyFireKitty.run'

function loadRun(): MyRun | null {
  try {
    const v = JSON.parse(localStorage.getItem(RUN_KEY) || 'null') as MyRun | null
    return v && typeof v.jobId === 'number' && typeof v.videoId === 'string' ? v : null
  } catch {
    return null
  }
}
function saveRun(run: MyRun | null): void {
  try {
    if (run) localStorage.setItem(RUN_KEY, JSON.stringify(run))
    else localStorage.removeItem(RUN_KEY)
  } catch {
    /* forgets on reload, still works */
  }
}

/** The video's length in minutes, read by the browser, or null when it can't
 *  tell (some MKV files). The engine checks again either way. */
function videoMinutes(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const v = document.createElement('video')
    const done = (m: number | null): void => {
      URL.revokeObjectURL(url)
      resolve(m)
    }
    v.preload = 'metadata'
    v.onloadedmetadata = () => done(Number.isFinite(v.duration) ? v.duration / 60 : null)
    v.onerror = () => done(null)
    setTimeout(() => done(null), 8000)
    v.src = url
  })
}

/** PUT the raw file, with upload progress (fetch has none). */
async function uploadFile(file: File, onProgress: (p: number) => void): Promise<string> {
  const h = await headers()
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', `${engineUrl()}/hosted/upload?name=${encodeURIComponent(file.name)}`)
    for (const [k, v] of Object.entries(h)) xhr.setRequestHeader(k, v)
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total)
    }
    xhr.onload = () => {
      let body: { video_id?: string; detail?: string } = {}
      try {
        body = JSON.parse(xhr.responseText || '{}')
      } catch {
        /* not JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300 && body.video_id) resolve(body.video_id)
      else reject(new Error(body.detail || t('The upload did not go through. Try again.')))
    }
    xhr.onerror = () => reject(new Error(t("Couldn't reach the engine. Check your connection and try again.")))
    xhr.send(file)
  })
}

function downloadUrl(clipId: number): string {
  const u = api.mediaUrl(clipId)
  return `${u}${u.includes('?') ? '&' : '?'}download=1`
}

const ACTIVE = new Set<Job['status']>(['queued', 'running'])

// ---- the page -------------------------------------------------------------------

type Boot = 'starting' | 'ready' | 'not-set-up' | 'failed'

const PAGE_WHERE =
  'the Clips Kitty Fire Kitty web page: Make Shorts (upload a gaming video and place the boxes; a video attached to an AI Chat message goes the same way), the run, the clips, and the finished example'

export default function HostedApp(): JSX.Element {
  const [boot, setBoot] = useState<Boot>(() => (firebaseConfigured() ? 'starting' : 'not-set-up'))
  const [bootError, setBootError] = useState('')
  const [session, setSession] = useState<HostedSession | null>(null)
  const [offline, setOffline] = useState(false)
  const [owner, setOwner] = useState(() => !!ownerToken())

  const [focus, setFocus] = useState('')
  // An upload and its layout: the run starts when both are done.
  const [upload, setUpload] = useState<PendingUpload | null>(null)
  const [picking, setPicking] = useState(false)
  const [startError, setStartError] = useState('')
  const [starting, setStarting] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  // The run AI Chat started, if the current upload or run is one.
  const chatFlow = useRef<ChatFlow | null>(null)
  const chatCount = useRef(0)

  const [run, setRun] = useState<MyRun | null>(() => loadRun())
  const [job, setJob] = useState<Job | null>(null)
  const [progress, setProgress] = useState<RunProgress | null>(null)
  // The run the page follows, for the session poll: a run AI Chat queued
  // shows here too (the session names the visitor's active job).
  const runRef = useRef<MyRun | null>(run)
  runRef.current = run
  const [clips, setClips] = useState<Clip[]>([])
  const [selected, setSelected] = useState<number | null>(null)

  const [example, setExample] = useState<{ videoId: string; clips: Clip[] } | null>(null)
  const [exampleBusy, setExampleBusy] = useState(false)
  const [exampleError, setExampleError] = useState('')

  const panelMode = useSyncExternalStore(subscribePanel, panelState).mode
  const [narrow, setNarrow] = useState(() => window.innerWidth < 768)

  // ---- start: Firebase and App Check, then the bridge loop -------------------
  useEffect(() => {
    if (boot !== 'starting') return
    let gone = false
    // The dev fake (hosted/fakeAi.ts) runs without Firebase. DEV is false in
    // build:hosted, so this check drops out of the real page.
    const fake = import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1'
    ;(fake ? Promise.resolve() : firebaseReady())
      .then(() => {
        if (gone) return
        startBridgeLoop()
        setBoot('ready')
      })
      .catch((e: unknown) => {
        if (gone) return
        const message = e instanceof Error ? e.message : String(e)
        setBootError(message)
        setBoot(/not set up/i.test(message) ? 'not-set-up' : 'failed')
      })
    return () => {
      gone = true
    }
  }, [boot])

  // Phone width: the chat starts closed the first time, so the page shows.
  useEffect(() => {
    const onResize = (): void => setNarrow(window.innerWidth < 768)
    window.addEventListener('resize', onResize)
    let remembered = false
    try {
      remembered = localStorage.getItem(MODE_KEY) !== null
    } catch {
      /* blocked storage */
    }
    if (!remembered && window.innerWidth < 768) setPanelMode('closed')
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // ---- the session, every 3 s: queue position, media token, samples ----------
  const pollSession = useCallback(async (): Promise<void> => {
    try {
      const res = await hostedFetch('/hosted/session')
      if (!res.ok) throw new Error(String(res.status))
      const s = readSession(await res.json())
      // A new token every poll would change each <video> src, and the
      // browser would fetch every clip again every 3 s.
      if (s.mediaToken && needsNewMediaToken(mediaToken(), s.mediaToken)) setMediaToken(s.mediaToken)
      setSession(s)
      if (s.activeJobId !== null && s.activeJobId !== runRef.current?.jobId) {
        // Queued somewhere else (AI Chat, another tab): follow it. Its video
        // id comes with the job (GET /jobs/{id}).
        const next = { jobId: s.activeJobId, videoId: '' }
        runRef.current = next
        saveRun(next)
        setClips([])
        setSelected(null)
        setJob(null)
        setProgress(null)
        setRun(next)
      }
      setOwner(s.owner || !!ownerToken())
      setOffline(false)
    } catch {
      setOffline(true)
    }
  }, [])

  useEffect(() => {
    if (boot !== 'ready') return
    void pollSession()
    const id = setInterval(() => void pollSession(), 3000)
    return () => clearInterval(id)
  }, [boot, pollSession])

  // ---- AI Chat's status lines for a run it started ----------------------------
  /** A line in AI Chat for this flow, under its own name (written in place). */
  const chatSay = (flow: ChatFlow | null | undefined, key: string, text: string): void => {
    if (flow) sayRunStatus(`${key}-${flow.id}`, text)
  }

  /** The video's length in minutes for the last line: the browser's reading,
   *  else the engine's (GET /videos), else unknown. */
  const flowMinutes = async (flow: ChatFlow, videoId: string): Promise<number | null> => {
    if (flow.minutes !== null) return flow.minutes
    try {
      const res = await hostedFetch('/videos')
      if (!res.ok) return null
      const list = (await res.json()) as { video_id?: string; duration?: number }[]
      const id = videoId || flow.videoId
      const row = Array.isArray(list) ? list.find((v) => v && v.video_id === id) : undefined
      return row && typeof row.duration === 'number' && row.duration > 0 ? row.duration / 60 : null
    } catch {
      return null
    }
  }

  /** The last line in AI Chat: how many Shorts, from how long a video. No list. */
  const reportChatRef = useRef({
    done: async (jobId: number, videoId: string, count: number): Promise<void> => {
      const flow = chatFlow.current
      if (!flow || flow.jobId !== jobId || flow.reported) return
      flow.reported = true
      const minutes = await flowMinutes(flow, videoId)
      chatSay(
        flow,
        'done',
        minutes === null
          ? count === 1
            ? t('Made 1 Short from your video.')
            : t('Made {n} Shorts from your video.').replace('{n}', String(count))
          : madeLine(count, minutes)
      )
    },
    stopped: (j: Job): void => {
      const flow = chatFlow.current
      if (!flow || flow.jobId !== j.id || flow.reported) return
      flow.reported = true
      const why = (j.error || '').trim()
      chatSay(flow, 'done', `${isStopped(j.status, j.error) ? t('The run stopped.') : t('The run failed.')}${why ? ` ${why}` : ''}`)
    }
  })

  // ---- the visitor's job, every 3 s while it runs ----------------------------
  const loadClips = useCallback(async (videoId: string): Promise<Clip[]> => {
    const res = await hostedFetch(`/videos/${encodeURIComponent(videoId)}/clips`)
    if (!res.ok) return []
    const list = (await res.json()) as Clip[]
    return Array.isArray(list) ? list : []
  }, [])

  useEffect(() => {
    if (boot !== 'ready' || !run) return
    let gone = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async (): Promise<void> => {
      try {
        const res = await hostedFetch(`/jobs/${run.jobId}`)
        if (res.status === 404) {
          // Deleted after 24 h, or another visitor id: forget it.
          if (!gone) {
            setRun(null)
            saveRun(null)
            setJob(null)
          }
          return
        }
        if (res.ok) {
          const raw = (await res.json()) as unknown
          const j = raw as Job
          if (gone) return
          setJob(j)
          setProgress(j.status === 'running' ? readProgress(raw) : null)
          if (j.status === 'done') {
            const videoId = run.videoId || jobVideoId(raw)
            const list = await loadClips(videoId)
            if (gone) return
            setClips(list)
            // Only clips with a rendered file count (a clip whose render failed has no path).
            void reportChatRef.current.done(j.id, videoId, list.filter((c) => !!c.path).length)
            return
          }
          if (!ACTIVE.has(j.status)) {
            reportChatRef.current.stopped(j)
            return
          }
        }
      } catch {
        /* the session poll shows the engine is away */
      }
      if (!gone) timer = setTimeout(() => void tick(), 3000)
    }
    void tick()
    return () => {
      gone = true
      if (timer) clearTimeout(timer)
    }
  }, [boot, run, loadClips])

  const busy = !!job && ACTIVE.has(job.status)

  // ---- start a run ------------------------------------------------------------
  const startRun = async (req: RunBody, flow: ChatFlow | null = null): Promise<void> => {
    setStartError('')
    setStarting(true)
    const fail = (message: string): void => {
      setStartError(message)
      chatSay(flow, 'run', message)
    }
    try {
      const res = await hostedFetch('/hosted/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(req)
      })
      if (!res.ok) {
        fail(await problem(res, t("Couldn't start the run. Try again in a moment.")))
        return
      }
      const body = (await res.json()) as { job_id?: number; video_id?: string }
      if (typeof body.job_id !== 'number' || !body.video_id) {
        fail(t("Couldn't start the run. Try again in a moment."))
        return
      }
      if (flow) {
        flow.jobId = body.job_id
        flow.videoId = body.video_id
        chatSay(flow, 'run', t('The run started. Gemini is working on your video; follow it in Your run on the page.'))
      }
      const next = { jobId: body.job_id, videoId: body.video_id }
      saveRun(next)
      runRef.current = next
      setClips([])
      setSelected(null)
      setJob(null)
      setProgress(null)
      setRun(next)
      void pollSession()
    } catch {
      fail(t("Couldn't reach the engine. Check your connection and try again."))
    } finally {
      setStarting(false)
    }
  }

  const runSample = (sample: Sample): void => void startRun(sampleRunBody(sample.name, focus))

  // The upload's run, once the upload is in and the layout is set.
  const uploadSeq = useRef(0)
  useEffect(() => {
    const req = uploadRunBody(upload, focus)
    // Not while the picker is open: the run waits for Use this layout (new
    // boxes) or X (the old ones), so an upload finishing mid-edit can't close it.
    if (!req || picking) return
    // Asked for in AI Chat: the run's lines go there too.
    const flow = chatFlow.current && chatFlow.current.seq === uploadSeq.current ? chatFlow.current : null
    uploadSeq.current += 1
    setUpload(null)
    setPicking(false)
    void startRun(req, flow)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [upload, picking])

  /** Make Shorts > Upload a video, and AI Chat with a video attached (`flow`):
   *  the same upload, picker and run. */
  const pickFile = async (file: File | undefined, flow: ChatFlow | null = null): Promise<void> => {
    if (!file) return
    setStartError('')
    const refuse = (message: string): void => {
      setStartError(message)
      chatSay(flow, 'upload', message)
    }
    // The engine takes these four (hosted/inputs.py UPLOAD_SUFFIXES): say so before uploading.
    if (!/\.(mp4|mov|webm|mkv)$/i.test(file.name)) {
      refuse(t('Upload an MP4, MOV, WebM or MKV file.'))
      return
    }
    const maxMb = session?.maxUploadMb ?? DEFAULT_MAX_MB
    const maxMin = session?.maxUploadMinutes ?? DEFAULT_MAX_MIN
    if (file.size > maxMb * 1024 * 1024) {
      refuse(t('That file is too big. The web demo takes videos up to {mb} MB.').replace('{mb}', String(maxMb)))
      return
    }
    const minutes = await videoMinutes(file)
    if (minutes !== null && minutes > maxMin + 0.05) {
      refuse(
        t('That video is {n} minutes long. The web demo takes videos up to {max} minutes.')
          .replace('{n}', String(Math.ceil(minutes)))
          .replace('{max}', String(maxMin))
      )
      return
    }
    // The upload and the picker start together: the boxes are placed while
    // the file goes up. Each change below is for this upload only.
    const seq = ++uploadSeq.current
    if (flow) {
      flow.seq = seq
      flow.minutes = minutes
      chatFlow.current = flow
      chatSay(flow, 'upload', uploadLine(file.name, 0))
    } else if (chatFlow.current && chatFlow.current.jobId === null) {
      // An upload from the form replaces a chat upload that never started.
      chatFlow.current = null
    }
    const mine =
      (f: (p: PendingUpload) => PendingUpload) =>
      (p: PendingUpload | null): PendingUpload | null =>
        p && uploadSeq.current === seq ? f(p) : p
    setUpload({ name: file.name, progress: 0, videoId: null, frames: null, layout: null, note: '' })
    setPicking(false)
    void grabFrames(file).then((frames) => {
      if (uploadSeq.current !== seq) return
      if (frames) {
        setUpload(mine((p) => ({ ...p, frames })))
        setPicking(true)
        if (flow) {
          chatSay(flow, 'layout', t('Place the Webcam and Game boxes on the page, then press Use this layout.'))
          // At phone width AI Chat covers the page: give the picker the screen.
          if (window.innerWidth < 768) setPanelMode('closed')
          requestAnimationFrame(() =>
            document.getElementById('fk-make')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          )
        }
      } else {
        setUpload(mine((p) => ({ ...p, layout: BLURRED, note: t(NO_FRAMES_LINE) })))
        chatSay(flow, 'layout', t(NO_FRAMES_LINE))
      }
    })
    try {
      const videoId = await uploadFile(file, (progress) => {
        setUpload(mine((p) => ({ ...p, progress })))
        const pct = Math.round(progress * 100)
        if (flow && uploadSeq.current === seq && pct !== flow.pct) {
          flow.pct = pct
          chatSay(flow, 'upload', uploadLine(file.name, progress))
        }
      })
      setUpload(mine((p) => ({ ...p, progress: 1, videoId })))
      if (uploadSeq.current === seq) chatSay(flow, 'upload', t('Uploaded {name}.').replace('{name}', file.name))
    } catch (e) {
      if (uploadSeq.current !== seq) return
      uploadSeq.current += 1
      setUpload(null)
      setPicking(false)
      const message = e instanceof Error ? e.message : String(e)
      setStartError(message)
      chatSay(flow, 'upload', message)
    }
  }

  // ---- AI Chat: "Clip this video" with an MP4 attached --------------------------
  const startFromChat = (req: ChatRunRequest): void => {
    const id = ++chatCount.current
    if (busy || starting || upload) {
      sayRunStatus(`busy-${id}`, t('One video at a time. Your current run is on the page.'))
      return
    }
    setFocus(focusFromRequest(req.text))
    const flow: ChatFlow = { id, seq: -1, minutes: null, videoId: '', jobId: null, pct: 0, reported: false }
    void pickFile(req.file, flow)
  }
  const startFromChatRef = useRef(startFromChat)
  startFromChatRef.current = startFromChat
  useEffect(() => {
    if (boot !== 'ready') return
    return onChatRun((req) => startFromChatRef.current(req))
  }, [boot])

  const retry = async (): Promise<void> => {
    if (!job || !run) return
    setStartError('')
    try {
      const res = await hostedFetch(`/jobs/${job.id}/retry`, { method: 'POST' })
      if (!res.ok) {
        setStartError(await problem(res, t("Couldn't retry. Try again in a moment.")))
        return
      }
      const body = (await res.json()) as { job_id?: number }
      const next = { jobId: typeof body.job_id === 'number' ? body.job_id : job.id, videoId: run.videoId }
      // A retried AI Chat run still reports back there.
      if (chatFlow.current?.jobId === job.id) {
        chatFlow.current.jobId = next.jobId
        chatFlow.current.reported = false
      }
      runRef.current = next
      saveRun(next)
      setJob(null)
      setProgress(null)
      setRun(next)
    } catch {
      setStartError(t("Couldn't reach the engine. Check your connection and try again."))
    }
  }

  const openExample = async (): Promise<void> => {
    const id = session?.publicVideoIds[0]
    if (!id) return
    setExampleError('')
    setExampleBusy(true)
    try {
      const list = await loadClips(id)
      if (!list.length) setExampleError(t('The finished example is not ready yet. Try again later.'))
      setExample({ videoId: id, clips: list })
      requestAnimationFrame(() =>
        document.getElementById('fk-example')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      )
    } catch {
      setExampleError(t("Couldn't reach the engine. Check your connection and try again."))
    } finally {
      setExampleBusy(false)
    }
  }

  const sample = session?.samples[0] ?? null
  const ready = boot === 'ready'
  const sourceUrl =
    session?.sourceUrl || (import.meta.env.VITE_SOURCE_URL as string | undefined) || 'https://github.com/ColinGPT9/clips-kitty-fire-kitty'
  const chatOpen = panelMode === 'open'

  return (
    <div className="h-screen flex bg-base text-ink">
      {/* A size container: the header switches on the page column's own
          width, which is the window minus AI Chat when the chat is open. */}
      <main className="@container flex-1 min-w-0 overflow-y-auto" id="fk-main">
        <div className="mx-auto w-full max-w-5xl px-4 sm:px-6 py-6 space-y-6">
          {/* 1. Header */}
          <header className={`grid gap-5 @3xl:items-start ${boot === 'not-set-up' ? '' : '@3xl:grid-cols-[1fr_minmax(280px,360px)]'}`}>
            <div className="flex items-start gap-4">
              <div className="relative shrink-0">
                <div aria-hidden className="fk-glow absolute -inset-4 rounded-full" />
                <img
                  src={kittyHead}
                  alt={t('The fire kitty, the little red and orange fire cat of Clips Kitty Fire Kitty')}
                  width={80}
                  height={80}
                  className="relative size-16 sm:size-20"
                />
              </div>
              <div className="min-w-0 flex-1">
                {/* Wraps rather than squeezing: when the title and the AI Chat
                    button don't fit side by side, the button goes below. */}
                <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
                  <h1 className="max-w-full break-words text-3xl sm:text-4xl font-extrabold tracking-tight leading-tight">
                    {t('Clips Kitty Fire Kitty')}
                  </h1>
                  {ready && (
                    /* The same AI Chat toggle as every page of the desktop app. */
                    <PanelToggle className="ml-auto !h-9 !px-3 !text-sm whitespace-nowrap" />
                  )}
                </div>
                <p className="mt-2 text-base sm:text-lg text-muted">
                  {t('Clips Kitty Fire Kitty turns a long video into Shorts with Gemini, on your own computer when it can.')}
                </p>
                <p className="mt-1 text-sm text-muted/90">
                  {t('Made for gameplay recordings with a facecam.')}
                </p>
                <p className="mt-1 text-sm text-muted/90">
                  {t('Made with Clips Kitty. No install, no account.')}
                </p>
              </div>
            </div>
            {boot !== 'not-set-up' && <GeminiPanel />}
          </header>

          {boot === 'not-set-up' && (
            <section className="card space-y-2" role="status">
              <h2 className="text-lg font-semibold">{t('This page is not set up yet')}</h2>
              <p className="text-sm text-muted">
                {t(
                  "Clips Kitty Fire Kitty needs its Firebase settings before it can make Shorts. The owner hasn't added them to this copy yet. Check back soon, or open the source code below."
                )}
              </p>
            </section>
          )}
          {boot === 'starting' && (
            <p className="text-sm text-muted" role="status">
              {t('Starting Clips Kitty Fire Kitty…')}
            </p>
          )}
          {boot === 'failed' && (
            <section className="card space-y-2" role="alert">
              <h2 className="text-lg font-semibold">{t("Clips Kitty Fire Kitty couldn't start")}</h2>
              <p className="text-sm text-muted">{bootError}</p>
              <button className="btn-ghost" onClick={() => location.reload()}>
                {t('Reload the page')}
              </button>
            </section>
          )}
          {ready && offline && (
            <p className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-warn" role="status">
              {t("Can't reach the Clips Kitty Fire Kitty engine right now. Trying again…")}
            </p>
          )}

          {ready && (
            <>
              {/* 2. Make Shorts */}
              <section aria-labelledby="fk-make" className="card space-y-4">
                <div>
                  <h2 id="fk-make" className="text-xl font-bold">
                    {t('Make Shorts')}
                  </h2>
                  <p className="text-sm text-muted">
                    {t(
                      'Upload a gaming video with a facecam (GTA 6 works best), then place the facecam and game boxes. Your videos and clips are only yours, and are deleted after 24 hours.'
                    )}
                  </p>
                </div>
                <div>
                  <label htmlFor="fk-focus" className="block text-sm font-medium mb-1">
                    {t('What should the clips be about?')}{' '}
                    <span className="font-normal text-muted">{t('(optional)')}</span>
                  </label>
                  <input
                    id="fk-focus"
                    className="input"
                    maxLength={300}
                    placeholder={t('For example: the funniest moments, or the robberies')}
                    value={focus}
                    onChange={(e) => setFocus(e.target.value)}
                    disabled={busy || starting || !!upload}
                  />
                </div>
                <div className="flex flex-col sm:flex-row gap-3 sm:items-start">
                  <button
                    className="btn-accent"
                    disabled={busy || starting || !!upload}
                    onClick={() => fileInput.current?.click()}
                  >
                    {t('Upload a video (up to {n} minutes)').replace(
                      '{n}',
                      String(session?.maxUploadMinutes ?? DEFAULT_MAX_MIN)
                    )}
                  </button>
                  <div className="flex flex-col gap-1">
                    <button
                      className="btn-ghost"
                      disabled={!sample || busy || starting || !!upload}
                      onClick={() => sample && runSample(sample)}
                      title={sample?.title || undefined}
                    >
                      {t('Try a sample gameplay recording')}
                    </button>
                    {sample && <span className="text-xs text-muted">{t('9 minutes of GTA 6 gameplay with a facecam')}</span>}
                  </div>
                  <input
                    ref={fileInput}
                    type="file"
                    accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.webm,.mkv"
                    className="hidden"
                    tabIndex={-1}
                    aria-hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0]
                      e.target.value = ''
                      void pickFile(f)
                    }}
                  />
                </div>
                {session && !sample && (
                  <p className="text-xs text-muted">{t('The sample is not on the server yet. Uploading works.')}</p>
                )}
                {busy && (
                  <p className="text-xs text-muted">{t('One video at a time. Your current run is below.')}</p>
                )}
                {upload && (
                  <div className="space-y-1" role="status">
                    <p className="text-sm">
                      {upload.videoId ? t('Uploaded') : t('Uploading')} <span className="font-medium">{upload.name}</span>
                      {upload.videoId ? '' : '…'}{' '}
                      <span className="text-muted tabular-nums">{Math.round(upload.progress * 100)}%</span>
                    </p>
                    <div
                      className="h-2 rounded-full bg-raised overflow-hidden"
                      role="progressbar"
                      aria-label={t('Upload')}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={Math.round(upload.progress * 100)}
                    >
                      <div className="h-full fk-fire-bar" style={{ width: `${Math.round(upload.progress * 100)}%` }} />
                    </div>
                    {upload.note && <p className="text-sm text-muted">{upload.note}</p>}
                    {upload.layout && upload.frames && (
                      <p className="text-sm">
                        {t('Layout:')} <span className="font-medium">{layoutName(upload.layout)}</span> ·{' '}
                        <button
                          className="text-accent font-medium underline underline-offset-2 hover:text-accent-strong"
                          onClick={() => setPicking(true)}
                        >
                          {t('Change')}
                        </button>
                      </p>
                    )}
                    {upload.layout && !upload.videoId && (
                      <p className="text-sm text-muted">{t('Starts when the upload finishes')}</p>
                    )}
                    {!upload.layout && upload.frames && !picking && (
                      <div className="flex flex-wrap items-center gap-2">
                        <button className="btn-accent" onClick={() => setPicking(true)}>
                          {t('Place the boxes')}
                        </button>
                        <span className="text-sm text-muted">{t('The run starts when the boxes are placed.')}</span>
                      </div>
                    )}
                    {!upload.layout && !upload.frames && (
                      <p className="text-sm text-muted">{t('Reading the frames of your video…')}</p>
                    )}
                  </div>
                )}
                {upload?.frames && picking && (
                  <LayoutStep
                    frames={upload.frames}
                    settings={upload.layout}
                    onDone={(layout) => setUpload((p) => (p ? { ...p, layout } : p))}
                    onClose={() => setPicking(false)}
                  />
                )}
                {startError && (
                  <p className="text-sm text-error" role="alert">
                    {startError}
                  </p>
                )}
              </section>

              {/* 3. The run */}
              {(run || job) && (
                <section aria-labelledby="fk-run" className="card space-y-4">
                  <h2 id="fk-run" className="text-xl font-bold">
                    {t('Your run')}
                  </h2>
                  <RunStatus job={job} session={session} progress={progress} onRetry={() => void retry()} />
                  {busy && (
                    <p className="flex items-center gap-2 rounded-lg bg-accent/10 border border-accent/40 px-3 py-2 text-sm">
                      <span aria-hidden className="size-2 rounded-full bg-accent animate-pulse" />
                      {t('Keep this tab open while Gemini works on your video.')}
                    </p>
                  )}
                  <ActivityList />
                </section>
              )}

              {/* 4. The clips */}
              {clips.length > 0 && (
                <ClipGrid
                  id="fk-clips"
                  title={t('Your Shorts')}
                  clips={clips}
                  selected={selected}
                  onSelect={setSelected}
                />
              )}
              {job?.status === 'done' && clips.length === 0 && (
                <p className="card text-sm text-muted">
                  {t('The run finished without clips. Try a different video, or other words in the box above.')}
                </p>
              )}

              {/* 5. The finished example. Hidden while the server names none
                  (HOSTED-SETUP step 10 sets it), so judges never meet a dead button. */}
              {!!session?.publicVideoIds.length && (
              <section aria-labelledby="fk-example-title" className="card space-y-3" id="fk-example">
                <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                  <div className="flex-1">
                    <h2 id="fk-example-title" className="text-xl font-bold">
                      {t('The finished example')}
                    </h2>
                    <p className="text-sm text-muted">
                      {t('Shorts that Clips Kitty Fire Kitty already made from the sample gameplay recording. Open them right away, no waiting.')}
                    </p>
                  </div>
                  <button
                    className="btn-ghost"
                    disabled={!session?.publicVideoIds.length || exampleBusy}
                    onClick={() => void openExample()}
                  >
                    {exampleBusy ? t('Opening…') : t('Open the finished example')}
                  </button>
                </div>
                {exampleError && <p className="text-sm text-muted">{exampleError}</p>}
                {example && example.clips.length > 0 && (
                  <ClipGrid
                    id="fk-example-clips"
                    clips={example.clips}
                    selected={selected}
                    onSelect={setSelected}
                  />
                )}
              </section>
              )}
            </>
          )}

          {/* 6. Footer */}
          <footer className="border-t border-raised/60 pt-5 pb-8 text-xs text-muted">
            <div className="flex flex-col md:flex-row gap-4 md:items-end">
              <div className="flex items-center gap-3 flex-1 min-w-0">
                <img src={kittyFull} alt="" aria-hidden width={56} height={56} className="size-14 shrink-0" />
                <div className="space-y-1 min-w-0">
                  {sample?.credit_text && (
                    <p>
                      {t('Sample video:')}{' '}
                      {sample.credit_url ? (
                        <a
                          className="text-accent underline-offset-2 hover:underline"
                          href={sample.credit_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {sample.credit_text}
                        </a>
                      ) : (
                        sample.credit_text
                      )}{' '}
                      ({sample.licence})
                    </p>
                  )}
                  <p>
                    {t('Built for #BuildHybridAI.')} {t('Uses Gemini through Firebase AI Logic.')}{' '}
                    {t('Made with Clips Kitty')}
                  </p>
                </div>
              </div>
              <nav aria-label={t('Links')} className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <a
                  className="text-accent underline-offset-2 hover:underline"
                  href={sourceUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  {t('Source code (AGPL-3.0)')}
                </a>
                {ready && <OwnerUnlock onChange={setOwner} />}
              </nav>
            </div>
            {owner && <p className="sr-only">{t('Owner mode on')}</p>}
          </footer>
        </div>
      </main>

      {/* Beside the page, like the desktop app: the one AI Chat panel. At
          phone width it opens as a full-width sheet over the page. */}
      {ready && (
        <div
          className={chatOpen && narrow ? 'fk-sheet' : 'contents'}
          // The sheet covers the whole page, so Escape closes it and the
          // cursor goes back to the AI Chat button. Docked beside the page,
          // the panel stays open, as in the desktop app.
          onKeyDown={(e) => {
            if (e.key !== 'Escape' || !(chatOpen && narrow) || e.defaultPrevented) return
            e.preventDefault()
            setPanelMode('closed')
            requestAnimationFrame(() => document.querySelector<HTMLElement>('[data-panel-toggle]')?.focus())
          }}
        >
          <AssistantPanel pageWhere={PAGE_WHERE} />
        </div>
      )}
    </div>
  )
}

// ---- pieces -----------------------------------------------------------------------

function RunStatus({
  job,
  session,
  progress,
  onRetry
}: {
  job: Job | null
  session: HostedSession | null
  progress: RunProgress | null
  onRetry: () => void
}): JSX.Element {
  if (!job) return <p className="text-sm text-muted">{t('Checking on your run…')}</p>
  if (job.status === 'queued') {
    const n = session?.position
    return (
      <p className="text-sm" role="status">
        {n && n > 1
          ? (session?.etaMinutes
              ? t('You are number {n} in line, about {m} minutes.').replace('{m}', String(Math.max(1, Math.round(session.etaMinutes))))
              : t('You are number {n} in line.')
            ).replace('{n}', String(n))
          : t('You are next in line. Starting soon…')}
      </p>
    )
  }
  if (job.status === 'running')
    return (
      <div className="space-y-2">
        <p className="text-sm" role="status">
          {t('Clips Kitty Fire Kitty is working on your video. Gemini answers each question in this tab.')}
        </p>
        <RunBar progress={progress} />
      </div>
    )
  if (job.status === 'done')
    return (
      <p className="text-sm text-success" role="status">
        {t('Done. Your Shorts are below.')}
      </p>
    )
  const stopped = isStopped(job.status, job.error)
  // "Stopped: the page was closed..." already says it stopped.
  const why = stopped ? (job.error || '').trim().replace(/^stopped[:.]?\s*/i, '') : job.error
  const whyText = why ? why.charAt(0).toUpperCase() + why.slice(1) : ''
  return (
    <div className="space-y-2" role={stopped ? 'status' : 'alert'}>
      <p className="text-sm">
        <span className={`font-semibold ${stopped ? 'text-ink' : 'text-error'}`}>
          {stopped ? t('Stopped.') : t('This run failed.')}
        </span>{' '}
        <span className="text-muted">{whyText}</span>
      </p>
      <button className="btn-accent" onClick={onRetry}>
        {t('Retry')}
      </button>
    </div>
  )
}

/** The run's progress, from the engine's own stage and percent while it
 *  runs. Before the first number arrives, a moving bar shows it is alive. */
function RunBar({ progress }: { progress: RunProgress | null }): JSX.Element {
  const pct = progress?.percent ?? null
  const eta = progress?.etaSeconds ?? null
  return (
    <div className="space-y-1">
      <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
        <span className="font-medium">{progress?.label || t('Working…')}</span>
        {pct !== null && <span className="text-muted tabular-nums">{pct}%</span>}
        {eta !== null && eta > 0 && (
          <span className="text-muted tabular-nums">
            {eta < 60
              ? t('about {n} s left').replace('{n}', String(eta))
              : t('about {n} min left').replace('{n}', String(Math.round(eta / 60)))}
          </span>
        )}
      </p>
      <div
        className="h-2 rounded-full bg-raised overflow-hidden"
        role="progressbar"
        aria-label={t('Run progress')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct ?? undefined}
      >
        <div
          className={`h-full fk-fire-bar transition-[width] duration-500 ${pct === null ? 'w-1/3 animate-pulse' : ''}`}
          style={pct === null ? undefined : { width: `${Math.max(2, pct)}%` }}
        />
      </div>
    </div>
  )
}

function ClipGrid({
  id,
  title,
  clips,
  selected,
  onSelect
}: {
  id: string
  title?: string
  clips: Clip[]
  selected: number | null
  onSelect: (id: number | null) => void
}): JSX.Element {
  const open = clips.find((c) => c.id === selected) ?? null
  return (
    <section aria-labelledby={title ? `${id}-title` : undefined} className={title ? 'card space-y-4' : 'space-y-4'} id={id}>
      {title && (
        <h2 id={`${id}-title`} className="text-xl font-bold">
          {title}
        </h2>
      )}
      {open && (
        <div className="flex flex-col sm:flex-row gap-4 rounded-xl bg-raised/50 p-3">
          <video
            key={open.id}
            src={api.mediaUrl(open.id)}
            controls
            autoPlay
            playsInline
            className="w-full sm:w-64 aspect-[9/16] rounded-lg bg-base object-contain"
          />
          <div className="flex-1 min-w-0 space-y-2">
            <p className="font-semibold">{open.title || open.hook || t('Untitled clip')}</p>
            {open.description && <p className="text-sm text-muted">{open.description}</p>}
            {open.hashtags?.length > 0 && (
              <p className="text-sm text-accent break-words">{open.hashtags.map((h) => (h.startsWith('#') ? h : `#${h}`)).join(' ')}</p>
            )}
            <div className="flex flex-wrap gap-2 pt-1">
              <a className="btn-accent" href={downloadUrl(open.id)} download>
                {t('Download')}
              </a>
              <button className="btn-ghost" onClick={() => onSelect(null)}>
                {t('Close')}
              </button>
            </div>
          </div>
        </div>
      )}
      <ul className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
        {clips.map((clip) => (
          <li key={clip.id} className="flex flex-col gap-1.5">
            <ClipCard clip={clip} selected={clip.id === selected} onClick={() => onSelect(clip.id)} />
            <a
              className="mt-auto block text-center text-xs text-accent underline-offset-2 hover:underline py-1"
              href={downloadUrl(clip.id)}
              download
            >
              {t('Download')}
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}
