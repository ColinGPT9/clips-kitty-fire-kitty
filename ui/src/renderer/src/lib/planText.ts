/** Words for AI Chat's plan card (components/Assistant.tsx). Plain
 *  functions, so they are tested without React. */
import { platformLabel } from './uploadpost'

/** A plan item's publish time, as the person's own clock shows it
 *  ("Nov 27, 1:43 PM"), from the ISO time the engine sends. Text that is
 *  not a time comes back as it is. */
export function planTime(iso: string, locale?: string): string {
  const when = new Date(iso)
  if (!iso || Number.isNaN(when.getTime())) return iso
  return when.toLocaleString(locale, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}

/** Platform ids as people write them: "youtube, tiktok" -> "YouTube, TikTok". */
export function planPlatforms(ids: string[]): string {
  return ids.map(platformLabel).join(', ')
}
