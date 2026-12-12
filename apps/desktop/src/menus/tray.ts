/** Dismissal belongs to one announcement. A new run of the same job is news again. */
import { field, isJsonArray, parseJson, type Json, type CronJobs } from '@hermes/wire'
import type { KeyValue } from '../core/kv'
import { createStore } from '../core/store'
import { jobTitle } from '../cron/model'

const KEY = 'hermes.desktop.notificationTray.v1'

const strings = (value: Json | undefined): readonly string[] =>
  isJsonArray(value) ? value.filter((item): item is string => typeof item === 'string') : []

const read = (kv: KeyValue) => {
  const value = parseJson(kv.get(KEY) ?? '')
  return { seen: strings(field(value, 'seen')), cleared: strings(field(value, 'cleared')) }
}

/** Keep the introduction cards' existing keys. Bound the history of per-run tokens. */
const merge = (previous: readonly string[], ids: readonly string[]) => {
  const keys = [...new Set([...previous, ...ids])]
  return [...keys.filter(id => !id.startsWith('[')), ...keys.filter(id => id.startsWith('[')).slice(-200)]
}

export const trayStore = (kv: KeyValue) => {
  const store = createStore(read(kv))
  const mark = (ids: readonly string[], clear: boolean) => {
    // A second window's dismissal may have arrived before its storage event.
    const current = read(kv)
    const next = {
      seen: merge(current.seen, ids),
      cleared: clear ? merge(current.cleared, ids) : current.cleared,
    }
    kv.set(KEY, JSON.stringify(next))
    store.set(next)
  }
  return {
    get: store.get,
    subscribe: store.subscribe,
    see: (ids: readonly string[]) => mark(ids, false),
    clear: (id: string) => mark([id], true),
    follow: () => kv.subscribe(key => key === KEY && store.set(read(kv))),
  }
}

interface RoutineNotice {
  readonly id: string
  readonly title: string
  readonly at: number
  readonly query: { connection: string; profile: string; job: string }
}

/** The scheduler alone knows whether a completed run had anything to report.
 * Older records without that flag don't produce a notification. */
export const latestResult = (
  connection: string,
  snapshots: readonly { profile: string; data: CronJobs }[],
): RoutineNotice | null => {
  let latest: RoutineNotice | null = null
  for (const { profile, data } of snapshots) {
    const options = new Map(data.options.map(option => [option.id, option]))
    const running = new Set(data.live.map(run => run.id))
    for (const job of data.jobs) {
      const at = job.last_run_at
      const saved = options.get(job.id)
      if (job.last_status !== 'ok' || at === null || running.has(job.id)) continue
      if (saved?.last_run_silent !== false || saved.delivery_error || saved.cancelled) continue
      const id = JSON.stringify([connection, profile, job.id, at])
      if (latest && (latest.at > at || (latest.at === at && latest.id <= id))) continue
      latest = { id, title: jobTitle(job), at, query: { connection, profile, job: job.id } }
    }
  }
  return latest
}
