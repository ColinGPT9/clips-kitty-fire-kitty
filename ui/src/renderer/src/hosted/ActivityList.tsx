import { useSyncExternalStore } from 'react'
import { t } from '../lib/i18n'
import { activityState, subscribeActivity, type ActivityRow } from './bridgeLoop'

/** Why a prompt went where it went, in plain words. The page's hybrid.ts
 *  sends these codes (DESIGN-FORK-v2 section 2). "fits" needs no words: the
 *  green chip says it. */
const REASONS: Record<string, string> = {
  fits: '',
  too_long: 'too long for the device',
  device_unavailable: "Gemini Nano isn't ready on this computer",
  no_device_api: 'this browser has no on-device Gemini',
  device_error: 'the device failed, so it was retried in the cloud',
  device_bad_json: "the device's answer wasn't usable, so it was retried in the cloud",
  device_slow: 'the device was slow, so the cloud answered first',
  audio_cloud_only: 'Speech goes to cloud Gemini: Firebase AI Logic sends only text and pictures to Gemini Nano.'
}

export function reasonText(reason: string | null | undefined): string {
  if (!reason) return ''
  const known = REASONS[reason]
  return known === undefined ? reason.replace(/_/g, ' ') : t(known)
}

function seconds(ms: number | null | undefined): string {
  if (!ms || ms < 0) return ''
  return ms < 10000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`
}

export function SourceBadge({ source }: { source: ActivityRow['source'] }): JSX.Element | null {
  if (source === 'on_device')
    return (
      <span className="shrink-0 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium bg-success/15 text-success border border-success/40">
        <span aria-hidden className="size-1.5 rounded-full bg-success" />
        {t('On your device')}
      </span>
    )
  if (source === 'in_cloud')
    return (
      <span className="shrink-0 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium bg-sky-400/15 text-sky-300 border border-sky-400/40">
        <span aria-hidden className="size-1.5 rounded-full bg-sky-300" />
        {t('Cloud')}
      </span>
    )
  return null
}

/** One row per prompt Gemini answered for this visit: what it was for, where
 *  it ran (the badge), why, and how long it took. Newest first. */
export default function ActivityList(): JSX.Element {
  const rows = useSyncExternalStore(subscribeActivity, activityState)
  const shown = [...rows].reverse()

  return (
    <section aria-labelledby="fk-activity-title">
      <h3 id="fk-activity-title" className="label mb-2">
        {t('What Gemini did')}
      </h3>
      {shown.length === 0 ? (
        <p className="text-sm text-muted">
          {t('Nothing yet. Each time Gemini answers for your video, it shows here with where it ran.')}
        </p>
      ) : (
        <ol className="space-y-1.5" aria-live="polite">
          {shown.map((row) => {
            const why = reasonText(row.reason)
            return (
              <li
                key={row.id}
                className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-raised/60 px-3 py-2 text-sm"
              >
                <span className="font-medium min-w-0 flex-1 truncate">{t(row.purpose || 'Thinking')}</span>
                {row.state === 'running' ? (
                  <span className="inline-flex items-center gap-1.5 text-xs text-muted">
                    <span aria-hidden className="size-2 rounded-full bg-accent animate-pulse" />
                    {t('Working…')}
                  </span>
                ) : row.state === 'failed' ? (
                  <span className="text-xs font-medium text-error">{t('Failed')}</span>
                ) : (
                  <SourceBadge source={row.source} />
                )}
                {row.state !== 'running' && seconds(row.ms) && (
                  <span className="text-xs text-muted tabular-nums">{seconds(row.ms)}</span>
                )}
                {row.state === 'running' && row.note && (
                  <span className="basis-full text-xs text-muted">{row.note}</span>
                )}
                {why && <span className="basis-full text-xs text-muted">{why}</span>}
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
