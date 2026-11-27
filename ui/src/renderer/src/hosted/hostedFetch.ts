/** How the Clips Kitty Fire Kitty page talks to its engine on the Lightsail server.
 *
 *  Every request carries three headers (design section 4):
 *  - `X-Firebase-AppCheck`: a fresh App Check token, which the engine checks
 *    against Google's public keys;
 *  - `X-CK-Visitor`: this browser's random visitor id (32 hex characters),
 *    made once and kept in localStorage, a new one if storage is blocked;
 *  - `X-CK-Owner`: only after the owner unlocked posting (OwnerUnlock), kept
 *    in sessionStorage so it ends with the tab.
 *
 *  Clip playback cannot send headers, so `<video src>` carries the visitor's
 *  media token instead (`?t=`), which the session poll keeps fresh.
 *
 *  No Firebase import at the top: lib/api.ts imports this file in the
 *  desktop build too, where every use of it is dead code and drops out. The
 *  App Check token is fetched through a dynamic import, only when asked. */

const VISITOR_KEY = 'clips-kitty-fire-kitty-visitor'
const OWNER_KEY = 'clips-kitty-fire-kitty-owner'

/** The engine, from VITE_ENGINE_URL, with no slash at the end. */
export function engineUrl(): string {
  return String(import.meta.env.VITE_ENGINE_URL ?? '').replace(/\/+$/, '')
}

let visitor = ''

function randomHex(bytes: number): string {
  const buf = new Uint8Array(bytes)
  crypto.getRandomValues(buf)
  return Array.from(buf, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** This browser's visitor id. Knowing it shows that visitor's videos, so it
 *  is random (128 bits) and never shown on the page. */
export function visitorId(): string {
  if (visitor) return visitor
  try {
    const kept = localStorage.getItem(VISITOR_KEY) ?? ''
    if (/^[0-9a-f]{32}$/.test(kept)) {
      visitor = kept
      return visitor
    }
  } catch {
    /* storage blocked: a new id for this page load */
  }
  visitor = randomHex(16)
  try {
    localStorage.setItem(VISITOR_KEY, visitor)
  } catch {
    /* kept in memory only */
  }
  return visitor
}

let media = ''

/** The visitor's media token from GET /hosted/session, for `?t=`. */
export function mediaToken(): string {
  return media
}

export function setMediaToken(token: string): void {
  media = String(token ?? '')
}

let owner: string | null | undefined
const ownerListeners = new Set<() => void>()

/** The owner token after the passphrase was accepted, or null. */
export function ownerToken(): string | null {
  if (owner === undefined) {
    try {
      owner = sessionStorage.getItem(OWNER_KEY) || null
    } catch {
      owner = null
    }
  }
  return owner
}

export function setOwnerToken(token: string | null): void {
  owner = token || null
  try {
    if (owner) sessionStorage.setItem(OWNER_KEY, owner)
    else sessionStorage.removeItem(OWNER_KEY)
  } catch {
    /* kept in memory only */
  }
  for (const listener of [...ownerListeners]) listener()
}

/** For useSyncExternalStore: the plan card's button follows the owner. */
export function subscribeOwner(listener: () => void): () => void {
  ownerListeners.add(listener)
  return () => {
    ownerListeners.delete(listener)
  }
}

/** A fresh App Check token. The dev fake sends VITE_FAKE_APPCHECK_TOKEN; the
 *  real page asks Firebase (which caches it and refreshes it on its own). */
async function appCheckHeader(): Promise<string> {
  if (import.meta.env.DEV && import.meta.env.VITE_FAKE_AI === '1') {
    return String(import.meta.env.VITE_FAKE_APPCHECK_TOKEN ?? '')
  }
  const { appCheckToken } = await import('./firebase')
  return appCheckToken()
}

/** The three headers, for lib/api.ts, the bridge loop and the MCP client. */
export async function headers(): Promise<Record<string, string>> {
  const out: Record<string, string> = {
    'X-Firebase-AppCheck': await appCheckHeader(),
    'X-CK-Visitor': visitorId()
  }
  const token = ownerToken()
  if (token) out['X-CK-Owner'] = token
  return out
}

/** Headers from a RequestInit, whatever shape they came in. */
export function plainHeaders(given: HeadersInit | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!given) return out
  if (typeof Headers !== 'undefined' && given instanceof Headers) {
    given.forEach((value, key) => {
      out[key] = value
    })
  } else if (Array.isArray(given)) {
    for (const [key, value] of given) out[key] = value
  } else {
    Object.assign(out, given as Record<string, string>)
  }
  return out
}

/** fetch() against the engine with the hosted headers. `path` starts with /. */
export async function hostedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(`${engineUrl()}${path}`, {
    ...init,
    headers: { ...plainHeaders(init.headers), ...(await headers()) }
  })
}

/** The engine's plain-words reason from an error response. */
export async function errorDetail(res: Response): Promise<string> {
  const body = await res.text().catch(() => '')
  try {
    const detail = (JSON.parse(body) as { detail?: unknown }).detail
    if (typeof detail === 'string' && detail) return detail
  } catch {
    /* not JSON */
  }
  return body.slice(0, 200) || `${res.status}`
}

/** hostedFetch for JSON, throwing the engine's reason on a refusal. */
export async function hostedJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await hostedFetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...plainHeaders(init.headers) }
  })
  if (!res.ok) throw new Error(await errorDetail(res))
  return res.json() as Promise<T>
}
