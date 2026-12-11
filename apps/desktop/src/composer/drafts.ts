/**
 * Saved drafts, shared by every window through storage (T11). One storage key per draft.
 * Each write reads the stored version first and writes the next one, so the stored value is
 * always the last user action on that draft, whichever window made it. Sending leaves a
 * tombstone, which never expires; a window writes only when its user acts, never from a
 * cached copy, so a sent draft cannot come back unless someone types again.
 */

import type { KeyValue } from '../core/kv'
import type { Unsubscribe } from '../core/store'
import type { Chip, Draft, Segment } from './draft'

const PREFIX = 'hermes.desktop.draft.v1:'

/** A Lamport version: the counter orders writes; the window id breaks ties. */
export interface Version {
  readonly counter: number
  readonly window: string
}

export interface SavedDraft {
  readonly version: Version
  /** Null once sent or cleared (a tombstone). */
  readonly draft: Draft | null
  /** Submissions whose refused text was put back here: putting it back twice is a no-op (T10). */
  readonly restored: readonly string[]
}

export interface Drafts {
  read(key: string): SavedDraft | null
  write(key: string, draft: Draft): SavedDraft
  /** The draft was sent: leave a tombstone. */
  discard(key: string): SavedDraft
  /** Put a refused submission's text back, once per submission. */
  restore(key: string, submission: string, draft: Draft): SavedDraft
  /** A fresh chat got its session: the draft moves to the session's key. */
  move(from: string, to: string): void
  subscribe(key: string, listener: () => void): Unsubscribe
}

export const newer = (a: Version, b: Version): boolean => a.counter > b.counter || (a.counter === b.counter && a.window > b.window)

const isChip = (value: unknown): value is Chip => {
  if (typeof value !== 'object' || value === null) return false
  const chip = value as Record<string, unknown>
  return typeof chip['id'] === 'string' && typeof chip['kind'] === 'string' && typeof chip['label'] === 'string'
}

const parseSegments = (value: unknown): Segment[] | null => {
  if (!Array.isArray(value)) return null
  const segments: Segment[] = []
  for (const item of value) {
    if (typeof item !== 'object' || item === null) return null
    const record = item as Record<string, unknown>
    if (record['kind'] === 'text' && typeof record['text'] === 'string') segments.push({ kind: 'text', text: record['text'] })
    else if (record['kind'] === 'chip' && isChip(record['chip'])) segments.push({ kind: 'chip', chip: record['chip'] })
    else return null
  }
  return segments
}

/** Parse what storage holds; anything malformed reads as no draft. */
export const parseSaved = (raw: string | null): SavedDraft | null => {
  if (raw === null) return null
  try {
    const value = JSON.parse(raw) as Record<string, unknown>
    const version = value['version'] as Record<string, unknown> | undefined
    if (typeof version?.['counter'] !== 'number' || typeof version['window'] !== 'string') return null
    const segments = value['segments'] === null ? null : parseSegments(value['segments'])
    if (segments === null && value['segments'] !== null) return null
    const restored = Array.isArray(value['restored']) ? value['restored'].filter((s): s is string => typeof s === 'string') : []
    return { version: { counter: version['counter'], window: version['window'] }, draft: segments === null ? null : { segments }, restored }
  } catch {
    return null
  }
}

export const createDrafts = (kv: KeyValue, window: string): Drafts => {
  const read = (key: string): SavedDraft | null => parseSaved(kv.get(PREFIX + key))

  const put = (key: string, edit: (current: SavedDraft | null) => Omit<SavedDraft, 'version'>): SavedDraft => {
    const current = read(key)
    const saved: SavedDraft = { version: { counter: (current?.version.counter ?? 0) + 1, window }, ...edit(current) }
    kv.set(PREFIX + key, JSON.stringify({ version: saved.version, segments: saved.draft?.segments ?? null, restored: saved.restored }))
    return saved
  }

  return {
    read,
    write: (key, draft) => put(key, current => ({ draft, restored: current?.restored ?? [] })),
    discard: key => put(key, current => ({ draft: null, restored: current?.restored ?? [] })),
    restore: (key, submission, draft) => {
      const current = read(key)
      if (current?.restored.includes(submission)) return current
      return put(key, now => {
        const kept = now?.draft?.segments ?? []
        return { draft: { segments: [...draft.segments, ...kept] }, restored: [...(now?.restored ?? []), submission] }
      })
    },
    move: (from, to) => {
      const source = read(from)
      if (source?.draft == null) return
      const target = read(to)
      if (target?.draft == null) put(to, now => ({ draft: source.draft, restored: now?.restored ?? [] }))
      put(from, now => ({ draft: null, restored: now?.restored ?? [] }))
    },
    subscribe: (key, listener) =>
      kv.subscribe(changed => {
        if (changed === PREFIX + key) listener()
      })
  }
}
