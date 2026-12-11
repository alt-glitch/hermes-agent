/**
 * The chat list's date dividers. The newest run of chats (a cluster of activity, about five
 * chats, ending at a quiet gap) stands unlabelled at the head; older chats fall under coarse
 * calendar buckets (earlier today, yesterday, earlier this week, last week, earlier this month,
 * a month, a month and year), one divider per bucket. A human day ends at 4 AM.
 */

const SECOND = 1000
const MINUTE = 60 * SECOND
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR
const ROLLOVER_HOURS = 4
const HEAD_TARGET = 5
const MIN_BREAK = 30 * MINUTE
const MAX_GAP = 8 * HOUR

export type BucketKind = 'today' | 'yesterday' | 'thisWeek' | 'lastWeek' | 'thisMonth' | 'month' | 'monthYear'

export interface Bucket {
  readonly kind: BucketKind
  readonly key: string
  /** Start of the bucket's nominal day (ms), for month labels. */
  readonly at: number
}

export type ListRow<T> =
  | { readonly kind: 'row'; readonly item: T }
  | { readonly kind: 'divider'; readonly bucket: Bucket }

const startOfDay = (ms: number): number => {
  const d = new Date(ms)
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
}

const nominalDay = (ms: number): number => startOfDay(ms - ROLLOVER_HOURS * HOUR)

const startOfWeek = (ms: number, firstDay: number): number => {
  const d = new Date(startOfDay(ms))
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() - firstDay + 7) % 7)).getTime()
}

/** The locale's first day of the week, in `Date.getDay()` numbering; Monday when unknown. */
export const weekStart = (locale?: string): number => {
  try {
    const info = new Intl.Locale(locale ?? new Intl.DateTimeFormat().resolvedOptions().locale) as unknown as {
      getWeekInfo?: () => { firstDay?: number }
      weekInfo?: { firstDay?: number }
    }
    const first = (info.getWeekInfo?.() ?? info.weekInfo)?.firstDay
    return typeof first === 'number' ? first % 7 : 1
  } catch {
    return 1
  }
}

export const bucketOf = (ms: number, now: number, firstDay: number): Bucket => {
  const day = nominalDay(ms)
  const today = nominalDay(now)
  const days = Math.round((today - day) / DAY)
  if (days <= 0) return { kind: 'today', key: 'today', at: day }
  if (days === 1) return { kind: 'yesterday', key: 'yesterday', at: day }
  const week = startOfWeek(today, firstDay)
  if (day >= week) return { kind: 'thisWeek', key: 'this-week', at: day }
  const w = new Date(week)
  if (day >= new Date(w.getFullYear(), w.getMonth(), w.getDate() - 7).getTime()) {
    return { kind: 'lastWeek', key: 'last-week', at: day }
  }
  const d = new Date(day)
  const n = new Date(today)
  const ym = `${d.getFullYear()}-${d.getMonth()}`
  if (d.getFullYear() !== n.getFullYear()) return { kind: 'monthYear', key: `my-${ym}`, at: day }
  if (d.getMonth() === n.getMonth()) return { kind: 'thisMonth', key: 'this-month', at: day }
  return { kind: 'month', key: `m-${ym}`, at: day }
}

/** The time at or after which a chat belongs to the unlabelled head; -Infinity: no head. */
const headCutoff = (times: readonly number[], now: number, firstDay: number): number => {
  const sorted = times.toSorted((a, b) => b - a)
  let best = -1
  let bestScore = Number.POSITIVE_INFINITY
  let ended = false
  for (let i = 1; i < sorted.length; i++) {
    const gap = (sorted[i - 1] ?? 0) - (sorted[i] ?? 0)
    const endsRun = gap > MAX_GAP
    if (gap >= MIN_BREAK || endsRun) {
      const score = Math.abs(Math.log(i / HEAD_TARGET))
      if (score < bestScore) {
        bestScore = score
        best = i
        ended = endsRun
      }
    }
    if (endsRun) break
  }
  if (best === -1) return Number.NEGATIVE_INFINITY
  if (
    ended &&
    bucketOf(sorted[0] ?? 0, now, firstDay).key === bucketOf(sorted[best] ?? 0, now, firstDay).key
  ) {
    return Number.POSITIVE_INFINITY
  }
  return sorted[best - 1] ?? Number.NEGATIVE_INFINITY
}

/** Interleave dividers into a list already sorted newest first. */
export const groupByRecency = <T>(
  items: readonly T[],
  timeOf: (item: T) => number,
  now: number,
  firstDay: number,
): ListRow<T>[] => {
  const cutoff = headCutoff(items.map(timeOf), now, firstDay)
  const rows: ListRow<T>[] = []
  const seen = new Set<string>()
  let last: string | null = null
  for (const item of items) {
    const ms = timeOf(item)
    if (ms >= cutoff) {
      rows.push({ kind: 'row', item })
      last = '__head__'
      continue
    }
    const bucket = bucketOf(ms, now, firstDay)
    if (bucket.key !== last) {
      last = bucket.key
      if (rows.length > 0 && !seen.has(bucket.key)) rows.push({ kind: 'divider', bucket })
      seen.add(bucket.key)
    }
    rows.push({ kind: 'row', item })
  }
  return rows
}
