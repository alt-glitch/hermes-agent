/** Times as the app prints them. */

import type { Translator } from '../i18n/load'

const MINUTE = 60_000
const HOUR = 3_600_000
const DAY = 86_400_000

/** A chat row's age: the coarsest whole unit, floored; under a minute reads "now". */
export const rowAge = (t: Translator, now: number, then: number): string => {
  const ms = Math.max(0, now - then)
  if (ms >= DAY) return `${Math.floor(ms / DAY)}${t.t('sidebar.row.ageDay')}`
  if (ms >= HOUR) return `${Math.floor(ms / HOUR)}${t.t('sidebar.row.ageHour')}`
  if (ms >= MINUTE) return `${Math.floor(ms / MINUTE)}${t.t('sidebar.row.ageMin')}`
  return t.t('sidebar.row.ageNow')
}

/** "11:38 AM" today, "Nov 29, 4:00 PM" on another day (main's message timestamps). */
export const clockTime = (seconds: number | null, now: number): string => {
  const at = new Date((seconds ?? 0) * 1000)
  // The machine's locale, not the app's language: main formats clock times with `Intl` defaults
  // (`lib/time.ts` `fmtClock`), so a Japanese interface on an en-US machine reads 11:38 AM.
  const time = at.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  if (at.toDateString() === new Date(now).toDateString()) return time
  return `${at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, ${time}`
}
