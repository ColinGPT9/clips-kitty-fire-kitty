import { useEffect, useRef, useState } from 'react'
import { t } from '../lib/i18n'
import { hostedFetch, ownerToken, setOwnerToken } from './hostedFetch'
import { readOwnerToken } from './pageState'

/** The footer's small "Owner" link (DESIGN-FORK-v2 section 4, Owner mode).
 *
 *  Opens a passphrase box. The engine checks it (5 wrong tries an hour) and
 *  returns an owner token, which hostedFetch keeps for this tab and sends as
 *  X-CK-Owner. Only the owner can post from the plan card. Visitors never
 *  need this. */
export default function OwnerUnlock({ onChange }: { onChange?: (owner: boolean) => void }): JSX.Element {
  const [open, setOpen] = useState(false)
  const [owner, setOwner] = useState(() => !!ownerToken())
  const [pass, setPass] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const opener = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (open) input.current?.focus()
  }, [open])

  const close = (refocus = false): void => {
    setOpen(false)
    setPass('')
    setError('')
    // Escape or Cancel: the cursor goes back to the Owner button.
    if (refocus) requestAnimationFrame(() => opener.current?.focus())
  }

  const submit = async (e: React.FormEvent): Promise<void> => {
    e.preventDefault()
    if (!pass || busy) return
    setBusy(true)
    setError('')
    try {
      const res = await hostedFetch('/hosted/owner', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ passphrase: pass })
      })
      const body = (await res.json().catch(() => ({}))) as { detail?: unknown }
      // The engine answers {owner_token, expires_in} (hosted/owner.py).
      const token = res.ok ? readOwnerToken(body) : ''
      if (!token) {
        setError((typeof body.detail === 'string' && body.detail) || t("That passphrase didn't work."))
        return
      }
      setOwnerToken(token)
      setOwner(true)
      onChange?.(true)
      close()
    } catch {
      setError(t("Couldn't reach the engine. Try again in a moment."))
    } finally {
      setBusy(false)
      setPass('')
    }
  }

  const lock = (): void => {
    setOwnerToken(null)
    setOwner(false)
    onChange?.(false)
  }

  if (owner)
    return (
      <span className="inline-flex items-center gap-2">
        <span className="text-success">{t('Owner mode on')}</span>
        <button className="underline-offset-2 hover:underline hover:text-ink" onClick={lock}>
          {t('Lock')}
        </button>
      </span>
    )

  return (
    <span className="relative inline-block">
      <button
        ref={opener}
        className="underline-offset-2 hover:underline hover:text-ink"
        aria-expanded={open}
        aria-controls="fk-owner-box"
        onClick={() => (open ? close() : setOpen(true))}
      >
        {t('Owner')}
      </button>
      {open && (
        <form
          id="fk-owner-box"
          onSubmit={(e) => void submit(e)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') close(true)
          }}
          className="absolute bottom-full right-0 mb-2 w-72 max-w-[calc(100vw-2rem)] rounded-xl border border-raised bg-surface p-3 shadow-xl space-y-2 text-left z-30"
        >
          <label htmlFor="fk-owner-pass" className="block text-sm font-medium text-ink">
            {t('Owner passphrase')}
          </label>
          <p className="text-xs text-muted">
            {t('Only for the app owner. It turns on posting to YouTube Shorts from the plan card.')}
          </p>
          <input
            id="fk-owner-pass"
            ref={input}
            type="password"
            autoComplete="current-password"
            className="input"
            value={pass}
            onChange={(e) => setPass(e.target.value)}
          />
          {error && (
            <p className="text-xs text-error" role="alert">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-ghost !px-3 !py-1.5 text-sm" onClick={() => close(true)}>
              {t('Cancel')}
            </button>
            <button type="submit" className="btn-accent !px-3 !py-1.5 text-sm" disabled={!pass || busy}>
              {busy ? t('Checking…') : t('Unlock')}
            </button>
          </div>
        </form>
      )}
    </span>
  )
}
