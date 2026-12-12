import { isJsonArray, isJsonObject, parseJson } from '@hermes/wire'
import type { KeyValue } from '../core/kv'

// main's table-width cache. The key follows a header across stream updates,
// conversations and restarts without putting transcript text in localStorage.
const CACHE = 'hermes.desktop.mdTableColumns.v1'
const WEEK = 7 * 24 * 60 * 60 * 1000
type Entry = { readonly t: number; readonly w: readonly number[] }

export const columnKey = (headers: readonly string[]) => {
  const source = [headers.length, ...headers].join('\u0001')
  let hash = 0
  for (let i = 0; i < source.length; i++) hash = (hash * 31 + source.charCodeAt(i)) >>> 0
  return hash.toString(36)
}

const entries = (kv: KeyValue, now: number) => {
  const valid = new Map<string, Entry>()
  const data = parseJson(kv.get(CACHE) ?? '')
  if (!isJsonObject(data) || data['v'] !== 1 || !isJsonObject(data['e'])) return valid
  for (const [key, entry] of Object.entries(data['e'])) {
    if (!isJsonObject(entry)) continue
    const time = entry['t']
    const widths = entry['w']
    if (
      typeof time === 'number' &&
      time > now - WEEK &&
      isJsonArray(widths) &&
      widths.length > 1 &&
      widths.every((value): value is number => typeof value === 'number' && value > 0 && value <= 100)
    )
      valid.set(key, { t: time, w: widths })
  }
  return valid
}

export const readColumns = (kv: KeyValue, now: number, key: string, count: number) => {
  const found = entries(kv, now).get(key)
  return found?.w.length === count ? found.w : null
}

export const saveColumns = (kv: KeyValue, now: number, key: string, widths: readonly number[] | null) => {
  const saved = entries(kv, now)
  saved.delete(key)
  if (widths) saved.set(key, { t: now, w: widths })
  if (!saved.size) {
    kv.remove(CACHE)
    return
  }
  const recent = [...saved].toSorted(([, a], [, b]) => a.t - b.t).slice(-64)
  kv.set(CACHE, JSON.stringify({ v: 1, e: Object.fromEntries(recent) }))
}

/** Move a boundary in CSS pixels. Only its neighbors trade space. Keep the
 * grab area usable even when a pair already measures under 96 pixels. */
export const moveBoundary = (pixels: readonly number[], index: number, change: number) => {
  const first = pixels[index]
  const second = pixels[index + 1]
  const total = pixels.reduce((sum, width) => sum + width, 0)
  if (first === undefined || second === undefined || total <= 0) return null
  const pair = first + second
  const min = Math.min(48, pair / 2)
  const adjusted = Math.min(pair - min, Math.max(min, first + change))
  const next = [...pixels]
  next[index] = adjusted
  next[index + 1] = pair - adjusted
  return next.map(width => (width / total) * 100)
}
