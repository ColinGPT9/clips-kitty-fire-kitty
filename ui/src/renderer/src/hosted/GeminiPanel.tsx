import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'
import { t } from '../lib/i18n'
import { countsState, deviceStatus, downloadDeviceModel, languageModel, subscribeCounts } from './hybrid'

type Status = 'checking' | 'available' | 'downloadable' | 'downloading' | 'unavailable' | 'unsupported'

/** The browser has no Prompt API at all (Firefox, Safari, an older Chrome):
 *  nothing is known about this computer, so the panel says so instead of
 *  blaming its disk or graphics card. The dev fake has its own answers. */
function browserLacksNano(): boolean {
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') return false
  return languageModel() === null
}

const CHROME_AI_DOC = 'https://developer.chrome.com/docs/ai/get-started'

/** Where Gemini runs for this visit (DESIGN-FORK-v2 section 5).
 *
 *  - ready: Gemini Nano answers on this computer when a prompt fits;
 *  - downloadable: a button that downloads it (Chrome needs a click to start
 *    the download), then a bar;
 *  - downloading: the bar;
 *  - unavailable: why, and that the cloud does the work instead;
 *  - unsupported: this browser has no Gemini Nano at all (not Chrome).
 *  Under it, how many answers came from the device and from the cloud.
 *  Nothing waits for the download: until Nano is ready, prompts go to the
 *  cloud on their own. */
export default function GeminiPanel(): JSX.Element {
  const [status, setStatus] = useState<Status>('checking')
  const [progress, setProgress] = useState<number | null>(null)
  const [error, setError] = useState('')
  const counts = useSyncExternalStore(subscribeCounts, countsState)

  const check = useCallback(async (): Promise<void> => {
    try {
      if (browserLacksNano()) {
        setStatus('unsupported')
        return
      }
      setStatus(await deviceStatus())
    } catch {
      setStatus('unavailable')
    }
  }, [])

  useEffect(() => {
    void check()
  }, [check])

  // Chrome may finish a download started earlier (another tab, a reload);
  // look again now and then while it is not ready.
  useEffect(() => {
    if (status !== 'downloading') return
    const id = setInterval(() => void check(), 5000)
    return () => clearInterval(id)
  }, [status, check])

  const download = async (): Promise<void> => {
    setError('')
    setStatus('downloading')
    setProgress(0)
    try {
      await downloadDeviceModel((p) => setProgress(Math.max(0, Math.min(1, p))))
      setProgress(1)
      await check()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setProgress(null)
      await check()
    }
  }

  const pct = progress === null ? null : Math.round(progress * 100)

  return (
    <section
      aria-labelledby="fk-gemini-title"
      className="rounded-xl border border-raised/80 bg-surface/90 p-4 space-y-3"
    >
      <h2 id="fk-gemini-title" className="label">
        {t('Gemini on this computer')}
      </h2>

      {status === 'checking' && (
        <p className="text-sm text-muted" role="status">
          {t('Checking whether this computer can run Gemini Nano…')}
        </p>
      )}

      {status === 'available' && (
        <p className="flex items-start gap-2 text-sm" role="status">
          <span aria-hidden className="mt-1.5 size-2.5 shrink-0 rounded-full bg-success" />
          <span>
            <span className="font-semibold text-success">{t('Gemini Nano is ready on this computer.')}</span>{' '}
            <span className="text-muted">
              {t('Prompts that fit run here, on your device. Bigger ones go to Gemini in the cloud.')}
            </span>
          </span>
        </p>
      )}

      {status === 'downloadable' && (
        <div className="space-y-2">
          <p className="text-sm text-muted">
            {t(
              'This computer can run Gemini Nano, but Chrome has not downloaded it yet. Until it is ready, Clips Kitty Fire Kitty uses Gemini in the cloud, so nothing waits.'
            )}
          </p>
          <button className="btn-accent" onClick={() => void download()}>
            {t('Download Gemini Nano')}
          </button>
        </div>
      )}

      {status === 'downloading' && (
        <div className="space-y-1.5" role="status">
          <p className="text-sm">
            {t('Downloading Gemini Nano into Chrome…')}{' '}
            <span className="text-muted">{t('Gemini in the cloud answers meanwhile.')}</span>
          </p>
          <div
            className="h-2 rounded-full bg-raised overflow-hidden"
            role="progressbar"
            aria-label={t('Gemini Nano download')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct ?? undefined}
          >
            <div
              className={`h-full fk-fire-bar transition-[width] duration-300 ${pct === null ? 'w-1/3 animate-pulse' : ''}`}
              style={pct === null ? undefined : { width: `${pct}%` }}
            />
          </div>
          {pct !== null && <p className="text-xs text-muted tabular-nums">{pct}%</p>}
        </div>
      )}

      {status === 'unavailable' && (
        <p className="text-sm text-muted" role="status">
          {t(
            "This computer can't run Gemini Nano (Chrome needs 22 GB of free disk space and a graphics card with more than 4 GB of memory, or 16 GB of RAM). Clips Kitty Fire Kitty uses Gemini in the cloud instead."
          )}{' '}
          <a
            className="text-accent underline-offset-2 hover:underline"
            href={CHROME_AI_DOC}
            target="_blank"
            rel="noreferrer"
          >
            {t("Chrome's requirements")}
          </a>
        </p>
      )}

      {status === 'unsupported' && (
        <p className="text-sm text-muted" role="status">
          {t(
            "This browser doesn't offer Gemini Nano. A recent Chrome on a computer does. Gemini in the cloud does the work meanwhile."
          )}{' '}
          <a
            className="text-accent underline-offset-2 hover:underline"
            href={CHROME_AI_DOC}
            target="_blank"
            rel="noreferrer"
          >
            {t("Chrome's requirements")}
          </a>
        </p>
      )}

      {error && (
        <p className="text-sm text-warn" role="alert">
          {t('The download stopped:')} {error}{' '}
          {t('Gemini in the cloud keeps working meanwhile.')}
        </p>
      )}

      {/* Under every status, not only when Gemini Nano is ready. */}
      <p className="text-sm text-muted">
        {t('Speech to text always goes to Gemini in the cloud. Firebase AI Logic sends only text and pictures to Gemini Nano.')}
      </p>

      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted tabular-nums" aria-live="polite">
        <span>
          {t('On your device')}: <span className="font-semibold text-ink">{counts.onDevice}</span>
        </span>
        <span>
          {t('Cloud')}: <span className="font-semibold text-ink">{counts.cloud}</span>
        </span>
        <span>{t('(answers this visit)')}</span>
      </p>
    </section>
  )
}
