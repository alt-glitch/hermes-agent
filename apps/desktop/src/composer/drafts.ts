/**
 * Saved drafts, shared by every window through storage (T11). One storage key per draft key.
 * A window writes a draft only when its user acts on it (types, sends, moves a fresh chat to
 * its session), synchronously, so storage always holds the last user action on each key,
 * whichever window made it. A window never writes from the copy it shows: a stale window that
 * closes or thaws writes nothing, so a sent draft cannot come back unless someone types again.
 */

import { s } from '@hermes/desktop-ipc'
import { isId, type Attachment, type AttachmentId } from '@hermes/wire'
import type { KeyValue } from '../core/kv'
import type { Unsubscribe } from '../core/store'
import { emptyDraft, type Chip, type Draft, type Segment } from './draft'

const PREFIX = 'hermes.desktop.draft.v1:'

export const draftStorageKey = (key: string): string => PREFIX + key

export interface SavedDraft {
  /** Null once sent (the record stays so `restored` survives the send). */
  readonly draft: Draft | null
  /** Server-staged files. No local path or file bytes in renderer storage. */
  readonly files?: readonly Attachment[]
  /** Submissions whose refused text was put back here: putting it back twice is a no-op (T10). */
  readonly restored: readonly string[]
}

export interface Drafts {
  read(key: string): SavedDraft | null
  write(key: string, draft: Draft, files?: readonly Attachment[]): void
  /** The draft was sent. */
  discard(key: string): void
  /** A send must not clear another window's newer draft, even before its storage event arrives. */
  discardIfCurrent(key: string, draft: Draft, files: readonly Attachment[]): boolean
  /** Put a refused submission's text back in front of what is there, once per submission. */
  restore(key: string, submission: string, draft: Draft, files?: readonly Attachment[]): void
  /** A fresh chat got its session: the draft moves to the session's key unless one is there. */
  move(from: string, to: string): void
  subscribe(key: string, listener: () => void): Unsubscribe
}

const CHIP_KINDS = new Set(['paste', 'command', 'ref', 'file', 'image', 'url'])
const CHIP_STATUSES = new Set(['reading', 'ready', 'failed'])

const parseChip = (value: unknown): Chip | null => {
  if (typeof value !== 'object' || value === null) return null
  const r = value as Record<string, unknown>
  const { id, kind, label, text, status, href } = r
  if (typeof id !== 'string' || typeof label !== 'string') return null
  if (
    typeof kind !== 'string' ||
    !CHIP_KINDS.has(kind) ||
    typeof status !== 'string' ||
    !CHIP_STATUSES.has(status)
  )
    return null
  if ((text !== null && typeof text !== 'string') || (href !== null && typeof href !== 'string')) return null
  return { id, kind: kind as Chip['kind'], label, text, status: status as Chip['status'], href }
}

/** Parse a stored segment list; anything malformed reads as null. */
export const parseDraft = (value: unknown): Draft | null => {
  if (!Array.isArray(value)) return null
  const segments: Segment[] = []
  for (const item of value) {
    if (typeof item !== 'object' || item === null) return null
    const r = item as Record<string, unknown>
    const chip = r['kind'] === 'chip' ? parseChip(r['chip']) : null
    if (r['kind'] === 'text' && typeof r['text'] === 'string')
      segments.push({ kind: 'text', text: r['text'] })
    else if (chip !== null) segments.push({ kind: 'chip', chip })
    else return null
  }
  return { segments }
}

const stagedFiles = s.array(
  s.object({
    id: s.brand(s.string(), (id): id is AttachmentId => isId('AttachmentId', id), 'attachment id'),
    mime: s.string(),
    name: s.string(),
    size: s.number({ int: true, min: 0 }),
  }),
)

export const parseSaved = (raw: string | null): SavedDraft | null => {
  if (raw === null) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof value !== 'object' || value === null) return null
  const r = value as Record<string, unknown>
  const draft = r['segments'] === null ? null : parseDraft(r['segments'])
  if (draft === null && r['segments'] !== null) return null
  const restored = Array.isArray(r['restored'])
    ? r['restored'].filter((id): id is string => typeof id === 'string')
    : []
  const files = stagedFiles.parse(r['files'])
  return { draft, restored, ...(files.ok && files.value.length ? { files: files.value } : {}) }
}

const sameSegment = (shown: Segment, saved: Segment | undefined): boolean => {
  if (shown.kind === 'text') return saved?.kind === 'text' && shown.text === saved.text
  if (saved?.kind !== 'chip') return false
  const a = shown.chip
  const b = saved.chip
  return (
    a.id === b.id &&
    a.kind === b.kind &&
    a.label === b.label &&
    a.status === b.status &&
    a.text === b.text &&
    a.href === b.href
  )
}

export const matchesDraft = (
  saved: Pick<SavedDraft, 'draft' | 'files'> | null,
  draft: Draft,
  files: readonly Attachment[],
): boolean => {
  const segments = saved?.draft?.segments ?? []
  const attachments = saved?.files ?? []
  return (
    segments.length === draft.segments.length &&
    draft.segments.every((segment, i) => sameSegment(segment, segments[i])) &&
    files.length === attachments.length &&
    files.every((file, i) => file.id === attachments[i]?.id)
  )
}

export const createDrafts = (kv: KeyValue): Drafts => {
  const read = (key: string): SavedDraft | null => parseSaved(kv.get(draftStorageKey(key)))
  const put = (key: string, saved: SavedDraft): void =>
    kv.set(
      draftStorageKey(key),
      JSON.stringify({
        segments: saved.draft?.segments ?? null,
        restored: saved.restored,
        files: saved.files,
      }),
    )
  const restoredOf = (key: string): readonly string[] => read(key)?.restored ?? []

  return {
    read,
    write: (key, draft, files) =>
      put(key, { draft, restored: restoredOf(key), ...(files?.length ? { files } : {}) }),
    discard: key => put(key, { draft: null, restored: restoredOf(key) }),
    discardIfCurrent: (key, draft, files) => {
      const latest = read(key)
      if (!matchesDraft(latest, draft, files)) return false
      put(key, { draft: null, restored: latest?.restored ?? [] })
      return true
    },
    restore: (key, submission, draft, files = []) => {
      const current = read(key)
      if (current?.restored.includes(submission)) return
      const kept = current?.draft?.segments ?? []
      put(key, {
        ...current,
        draft: { segments: [...draft.segments, ...kept] },
        files: [...files, ...(current?.files ?? []).filter(item => !files.some(file => file.id === item.id))],
        restored: [...(current?.restored ?? []), submission],
      })
    },
    move: (from, to) => {
      const source = read(from)
      if (!source?.draft) return
      if ((read(to)?.draft ?? null) === null) put(to, { ...source, restored: restoredOf(to) })
      put(from, { draft: null, restored: restoredOf(from) })
    },
    subscribe: (key, listener) =>
      kv.subscribe(changed => {
        if (changed === draftStorageKey(key)) listener()
      }),
  }
}

/** One window's composer view of one draft key. */
export interface DraftSlot {
  key(): string
  shown(): Draft
  /** The user changed the draft. */
  edit(next: Draft): void
  /** The user sent the draft; returns what was sent. */
  send(): Draft
  /** The fresh chat this slot shows got its session key. */
  rehome(to: string): void
  /** The window or composer closes. Writes nothing (see the module comment). */
  close(): void
}

export const createDraftSlot = (drafts: Drafts, initialKey: string): DraftSlot => {
  let key = initialKey
  let shown: Draft = drafts.read(key)?.draft ?? emptyDraft
  const listen = (): Unsubscribe =>
    drafts.subscribe(key, () => {
      shown = drafts.read(key)?.draft ?? emptyDraft
    })
  let unsubscribe = listen()
  return {
    key: () => key,
    shown: () => shown,
    edit: next => {
      shown = next
      drafts.write(key, next)
    },
    send: () => {
      const sent = shown
      shown = emptyDraft
      drafts.discard(key)
      return sent
    },
    rehome: to => {
      drafts.move(key, to)
      unsubscribe()
      key = to
      shown = drafts.read(key)?.draft ?? emptyDraft
      unsubscribe = listen()
    },
    close: () => unsubscribe(),
  }
}
