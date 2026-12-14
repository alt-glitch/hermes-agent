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

/** One formatter pair per locale: building an Intl formatter per call (what `toLocaleTimeString`
 * does) cost a long thread's every footer a fresh one. */
const formats = new Map<string, { readonly time: Intl.DateTimeFormat; readonly day: Intl.DateTimeFormat }>()
const formatsFor = (locale: string) => {
  let found = formats.get(locale)
  if (found === undefined) {
    found = {
      time: new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit' }),
      day: new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric' }),
    }
    formats.set(locale, found)
  }
  return found
}

/** "11:38 AM" today, "Nov 29, 4:00 PM" on another day (main's message timestamps). */
export const clockTime = (seconds: number | null, locale: string, now: number): string => {
  const at = new Date((seconds ?? 0) * 1000)
  const { time: timeFormat, day } = formatsFor(locale)
  const time = timeFormat.format(at)
  if (at.toDateString() === new Date(now).toDateString()) return time
  return `${day.format(at)}, ${time}`
}
