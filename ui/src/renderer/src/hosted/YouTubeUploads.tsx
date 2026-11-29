import { useEffect, useState, useSyncExternalStore } from 'react'
import { t } from '../lib/i18n'
import type { PublishPlanItem } from '../lib/types'
import { hostedJson } from './hostedFetch'
import { subscribeUploads, uploadRows, youtubeReadiness, type UploadRow } from './youtubePost'

/** Whether the owner's YouTube is ready, asked when a YouTube plan card shows
 *  for the owner. Visitors never ask: the channel's details are the owner's. */
export function useYouTubeReady(asking: boolean): { ready: boolean | null; note: string } {
  const [state, setState] = useState<{ ready: boolean | null; note: string }>({ ready: null, note: '' })
  useEffect(() => {
    if (!asking) {
      setState({ ready: null, note: '' })
      return
    }
    let live = true
    youtubeReadiness(hostedJson).then((s) => {
      if (live) setState(s)
    })
    return () => {
      live = false
    }
  }, [asking])
  return state
}

/** The privacy each item goes up with, for the card. */
export function planPrivacy(plan: PublishPlanItem[]): string {
  const all = [...new Set(plan.map((i) => i.privacy || 'public'))]
  return all.join(', ')
}

const STATE_WORDS: Record<UploadRow['state'], string> = {
  starting: 'Starting',
  uploading: 'Uploading to YouTube',
  done: 'On YouTube Shorts',
  failed: 'Not posted'
}

/** The uploads the owner's click started: progress, then the Short's link and
 *  the privacy YouTube applied. */
export default function YouTubeUploads(): JSX.Element | null {
  const rows = useSyncExternalStore(subscribeUploads, uploadRows)
  if (!rows.length) return null
  return (
    <div className="mt-2 border border-raised rounded-lg p-2 space-y-1" aria-live="polite">
      <p className="text-xs font-medium">{t("YouTube Shorts, posted with YouTube's own upload")}</p>
      {rows.map((row) => (
        <div key={row.clip_id} className="text-[11px]">
          <p className={row.state === 'failed' ? 'text-warn' : 'text-muted'}>
            {row.title.slice(0, 48)} · {t(STATE_WORDS[row.state])}
            {row.state === 'done' && row.privacy ? ` (${t(row.privacy)})` : ''}
            {row.state === 'uploading' || row.state === 'starting' ? '…' : ''}
          </p>
          {row.url && (
            <a className="text-accent underline break-all" href={row.url} target="_blank" rel="noopener noreferrer">
              {row.url}
            </a>
          )}
          {row.note && <p className="text-muted">{t(row.note)}</p>}
        </div>
      ))}
    </div>
  )
}
