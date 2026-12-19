/** Only the user can retry a send interrupted before its receipt. Persist the
 * exact wire request, including staged file IDs and first-turn creation data.
 * Never reconstruct it from the profile or the working folder on restart. */
import {
  decode,
  field,
  isJsonArray,
  parseJson,
  type Attachment,
  type RequestId,
  type Send,
} from '@hermes/wire'
import { createDrafts, draftStorageKey, parseDraft } from '../composer/drafts'
import { emptyDraft, insertText, outgoing, type Draft } from '../composer/draft'
import type { ComposerBuffer } from '../composer/buffer'
import { refKey, type SessionRef } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createStore, type ReadStore } from '../core/store'
import { messageOf } from '../transcript/order'
import type { Transcript } from '../transcript/types'

export interface InterruptedSend {
  readonly refused?: boolean
  /**
   * A Retry the server answered `unknown`: the turn ran in a server that died before it ended, so
   * what it did is unknown and it never runs again under its id (harness 34). Only a new request
   * sends its words again; main's queue shows it as "Turn lost during restart" with Discard.
   */
  readonly lost?: boolean
  readonly draft?: Draft
  readonly input: Send
  readonly attachments: readonly Attachment[]
  readonly at: number
}

export function recoverSends(
  kv: KeyValue,
  ref: SessionRef,
  transcript: ReadStore<Transcript>,
  report: (error: unknown) => void,
) {
  const scope = refKey(ref)
  const drafts = createDrafts(kv)
  const draftKey = draftStorageKey(scope)
  const restored = () => drafts.read(scope)?.restored ?? []
  const prefix = 'hermes.desktop.send.v1:' + scope + '/'
  const key = (request: RequestId) => prefix + encodeURIComponent(request)
  const pending = createStore<readonly InterruptedSend[]>([])
  const active = new Set<RequestId>()
  const read = (path: string): InterruptedSend | null => {
    const record = parseJson(kv.get(path) ?? '')
    const files = field(record, 'attachments')
    const at = field(record, 'at')
    if (field(record, 'scope') !== scope || !isJsonArray(files) || typeof at !== 'number') return null
    try {
      const input = decode('Send', field(record, 'input'))
      if (input.session !== ref.sessionId || key(input.request) !== path) return null
      if (
        input.notice ||
        input.instructions ||
        input.widget ||
        (input.create && input.create.source !== 'desktop')
      )
        return null
      const attachments = files.map(file => decode('Attachment', file))
      if (
        input.attachments?.length !== files.length ||
        attachments.some((file, i) => file.id !== input.attachments?.[i])
      )
        return null
      const draft = parseDraft(field(field(record, 'draft'), 'segments'))
      if (draft && outgoing(draft).text.trim() !== input.text) return null
      return {
        input,
        attachments,
        at,
        ...(draft && { draft }),
        refused: field(record, 'refused') === true,
        ...(field(record, 'lost') === true && { lost: true }),
      }
    } catch {
      return null
    }
  }
  const confirmed = (request: RequestId) => {
    const state = transcript.get()
    return (
      state.stored.has(messageOf(request)) ||
      state.turn?.request === request ||
      state.queue.some(row => row.request === request)
    )
  }
  const dismiss = (request: RequestId) => {
    if (active.has(request)) return
    pending.update(rows => rows.filter(row => row.input.request !== request))
    try {
      kv.remove(key(request))
    } catch (error) {
      // The server already owns an admitted prompt. Storage failure cannot
      // make it a refusal, even if cleanup must wait for the next launch.
      report(error)
    }
  }
  const reconcile = (returned: readonly string[] = []) => {
    for (const { input, lost } of pending.get()) {
      // A lost prompt's row is stored (the dead server stored it before it ran): that confirms
      // nothing about its turn, so only Discard or a new send retires it.
      if ((!lost && confirmed(input.request)) || returned.includes(input.request)) dismiss(input.request)
    }
  }
  const refresh = () => {
    pending.set(
      kv
        .keys(prefix)
        .map(read)
        .filter((entry): entry is InterruptedSend => !!entry && !active.has(entry.input.request))
        .toSorted((a, b) => a.at - b.at),
    )
    // A refused prompt can have reached the draft before journal removal failed.
    // Its restore receipt survives even when the user has since sent that draft.
    if (pending.get().length) reconcile(restored())
  }
  refresh()
  const stop = transcript.subscribe(reconcile)
  const unlisten = kv.subscribe(changed => {
    if (changed.startsWith(prefix)) refresh()
    else if (changed === draftKey && pending.get().length) reconcile(restored())
  })
  return {
    pending,
    dismiss,
    prepare(entry: InterruptedSend, clear: () => void) {
      const { request } = entry.input
      kv.set(key(request), JSON.stringify({ ...entry, scope }))
      active.add(request)
      try {
        clear()
      } catch (error) {
        active.delete(request)
        dismiss(request)
        throw error
      }
    },
    claim(request: RequestId) {
      if (active.has(request) || !pending.get().some(entry => entry.input.request === request)) return null
      const saved = read(key(request))
      if (!saved || saved.refused || saved.lost || confirmed(request) || restored().includes(request)) {
        refresh()
        return null
      }
      active.add(request)
      pending.update(rows => rows.filter(row => row.input.request !== request))
      return saved
    },
    settle(
      request: RequestId,
      outcome: 'admitted' | 'refused' | 'unknown' | 'lost',
      restore?: (scope: string, request: RequestId) => boolean | void,
    ) {
      if (!active.delete(request)) return
      if (outcome === 'lost') {
        const entry = read(key(request))
        if (entry) {
          try {
            kv.set(key(request), JSON.stringify({ ...entry, scope, lost: true }))
          } catch (error) {
            report(error)
          }
        }
        return refresh()
      }
      if (outcome === 'admitted' || confirmed(request)) return dismiss(request)
      if (outcome === 'refused') {
        const entry = read(key(request))
        if (!entry) return refresh()
        try {
          if (restore && restore(scope, request) !== false) return dismiss(request)
        } catch (error) {
          report(error)
        }
        try {
          kv.set(key(request), JSON.stringify({ ...entry, scope, refused: true }))
        } catch (error) {
          report(error)
        }
      }
      refresh()
    },
    /**
     * A lost prompt's words again under `fresh`, a new request (the session exists by now, so no
     * creation data): journaled before the lost record goes, so a crash in between keeps one of them.
     */
    reissue(request: RequestId, fresh: RequestId): InterruptedSend | null {
      const saved = active.has(request) ? null : read(key(request))
      if (!saved?.lost) return null
      const { create: _created, ...input } = saved.input
      const entry: InterruptedSend = {
        input: { ...input, request: fresh },
        attachments: saved.attachments,
        at: saved.at,
        ...(saved.draft && { draft: saved.draft }),
      }
      kv.set(key(fresh), JSON.stringify({ ...entry, scope }))
      active.add(fresh)
      dismiss(request)
      return entry
    },
    restore(request: RequestId, buffer: ComposerBuffer) {
      const entry = read(key(request))
      if (!entry?.refused || active.has(request) || confirmed(request)) {
        refresh()
        return false
      }
      try {
        const draft = entry.draft ?? insertText(emptyDraft, 0, entry.input.text)
        if (!buffer.restoreOnce(scope, request, draft, entry.attachments)) return false
        dismiss(request)
        return true
      } catch (error) {
        report(error)
        return false
      }
    },
    close() {
      stop()
      unlisten()
    },
  }
}
