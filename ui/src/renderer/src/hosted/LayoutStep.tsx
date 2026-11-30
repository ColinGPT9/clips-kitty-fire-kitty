/** Clips Kitty Fire Kitty: the person places the facecam and game boxes on
 *  stills of their own file, in the desktop app's gameplay layout picker.
 *
 *  No AI model and no engine route is used for this: the stills are grabbed
 *  inside the tab from the local file (a <video> with a blob: source, drawn to
 *  a canvas, kept as data: URLs, because the page's CSP allows data: images
 *  and blob: media only), and the picker runs with `noEngine`. */
import GamingLayoutEditor from '../components/GamingLayoutEditor'
import { PRESETS } from '../lib/gamingLayout'
import { t } from '../lib/i18n'
import type { GamingSettings } from '../lib/types'

/** Where the stills are taken, as shares of the video (the picker's FRAMES). */
export const FRAME_AT = [0.1, 0.3, 0.5, 0.7, 0.9]

export type Frames = Record<number, string>

/** The model-free default when there are no boxes: the whole game with a
 *  blurred background and no webcam. */
export const BLURRED: GamingSettings = { preset: 'blurred', cam: null, by: 'user' }

/** Where the picker starts: facecam on top, the game zoomed to fill below,
 *  on the YouTube Shorts preview, so the Short keeps clear of YouTube Shorts'
 *  buttons and caption (gaming/layouts.json safe_zones.shorts). The desktop
 *  picker's own default is unchanged. */
export const START: GamingSettings = { preset: 'split', order: 'cam_top', game_fit: 'fill', safe: 'shorts' }

export const NO_FRAMES_LINE = "Chrome can't show this file's frames, so the game fills the Short with no webcam."

export interface RunOptions {
  focus?: string
  layout: 'gaming'
  gaming_layout?: GamingSettings
}

export interface RunBody {
  source: string
  options: RunOptions
}

function withFocus(options: RunOptions, focus: string): RunOptions {
  const words = focus.trim()
  if (words) options.focus = words.slice(0, 300)
  return options
}

/** The sample's run: no boxes, so the server uses the sample's saved layout. */
export function sampleRunBody(name: string, focus: string): RunBody {
  return { source: `sample:${name}`, options: withFocus({ layout: 'gaming' }, focus) }
}

/** An upload waiting for its run. The run starts only when the upload has
 *  finished (`videoId`) and the layout is set (`layout`). */
export interface PendingUpload {
  name: string
  progress: number
  videoId: string | null
  /** The stills for the picker; null when Chrome could not read the file. */
  frames: Frames | null
  layout: GamingSettings | null
  /** The one line shown when the picker was skipped. */
  note: string
}

/** The run to start for an upload, or null while it still waits. */
export function uploadRunBody(p: PendingUpload | null, focus: string): RunBody | null {
  if (!p || !p.videoId || !p.layout) return null
  return { source: `upload:${p.videoId}`, options: withFocus({ layout: 'gaming', gaming_layout: p.layout }, focus) }
}

/** The layout's name for "Layout: Split". */
export function layoutName(s: GamingSettings): string {
  return t(PRESETS[s.preset ?? '']?.label ?? 'Blurred')
}

/** 5 stills of the local file, as JPEG data: URLs, or null when the browser
 *  can't decode it (some HEVC MOV or MKV files) or takes over `timeoutMs`. */
export function grabFrames(file: Blob, timeoutMs = 8000): Promise<Frames | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const v = document.createElement('video')
    let over = false
    const finish = (out: Frames | null): void => {
      if (over) return
      over = true
      clearTimeout(timer)
      v.removeAttribute('src')
      URL.revokeObjectURL(url)
      resolve(out)
    }
    const timer = setTimeout(() => finish(null), timeoutMs)
    const seekTo = (s: number): Promise<void> =>
      new Promise((ok, fail) => {
        v.onseeked = () => ok()
        v.onerror = () => fail(new Error('decode'))
        v.currentTime = s
      })
    v.muted = true
    v.preload = 'auto'
    v.onerror = () => finish(null)
    v.onloadeddata = async () => {
      try {
        const d = v.duration
        if (!Number.isFinite(d) || d <= 0 || !v.videoWidth || !v.videoHeight) throw new Error('no size')
        const canvas = document.createElement('canvas')
        canvas.width = v.videoWidth
        canvas.height = v.videoHeight
        const ctx = canvas.getContext('2d')
        if (!ctx) throw new Error('no canvas')
        const out: Frames = {}
        for (const f of FRAME_AT) {
          if (over) return
          await seekTo(Math.min(d * f, Math.max(0, d - 0.05)))
          ctx.drawImage(v, 0, 0, canvas.width, canvas.height)
          out[f] = canvas.toDataURL('image/jpeg', 0.8)
        }
        finish(out)
      } catch {
        finish(null)
      }
    }
    v.src = url
  })
}

/** The picker, on the stills, with no engine. Closing it without "Use this
 *  layout" only closes it: the page keeps the upload and offers "Place the
 *  boxes" to open it again. */
export default function LayoutStep({
  frames,
  settings,
  onDone,
  onClose
}: {
  frames: Frames
  settings?: GamingSettings | null
  onDone: (settings: GamingSettings) => void
  onClose: () => void
}): JSX.Element {
  return (
    <GamingLayoutEditor
      source={{}}
      context="video"
      settings={settings ?? START}
      remember={false}
      canRemember={false}
      frames={frames}
      noEngine
      onClose={onClose}
      onDone={(s) => onDone({ ...s, by: 'user' })}
    />
  )
}
