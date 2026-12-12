/** A composer belongs to its chat, including while another tab is in front.
 * File uploads and refused sends land back here even if its editor has gone. */
import type { Attachment } from '@hermes/wire'
import { createStore, NONE } from '../core/store'
import { draftLength, emptyDraft, insertText, isEmptyDraft, outgoing, type Draft } from './draft'
import { draftStorageKey, matchesDraft, type Drafts } from './drafts'
import { createUploads } from './uploads'

export const createBuffer = (drafts: Drafts, initialKey: string) => {
  let key = initialKey
  const read = () => {
    const saved = drafts.read(key)
    return { draft: saved?.draft ?? emptyDraft, files: saved?.files ?? NONE }
  }
  const state = createStore(read())
  const uploads = createUploads()
  type Content = ReturnType<typeof read>
  type Conflict = Content & { reviewedFiles: readonly Attachment[] }
  type Unsaved = { base: Content; error: string; conflict?: Conflict }
  const unsaved = createStore<Unsaved | null>(null)
  const persist = ({ draft, files }: Content) => {
    if (isEmptyDraft(draft) && !files.length) drafts.discard(key)
    else drafts.write(key, draft, files)
  }
  // Another editor's file selection may have changed before its storage
  // event arrives. Don't let typing authorize a different attachment list.
  // A storage failure also requires rechecking the text before retrying.
  const save = (base: Content, confirmed?: Conflict, checkText = false) => {
    try {
      const expected = confirmed ?? base
      const latest = read()
      const shown = state.get()
      if (
        (checkText || unsaved.get() || latest.files.length || expected.files.length) &&
        !matchesDraft(latest, expected.draft, expected.files)
      ) {
        // Typing keeps the latest file selection. A refused turn may also
        // have returned files that were never in either stored version.
        const known = new Set([...base.files, ...latest.files].map(file => file.id))
        const returned = shown.files.filter(file => !known.has(file.id))
        const conflict = { ...latest, reviewedFiles: [...returned, ...latest.files] }
        unsaved.set({ base, conflict, error: 'Another window changed this draft.' })
        return
      }
      const resolved = confirmed ? { draft: shown.draft, files: confirmed.reviewedFiles } : shown
      persist(resolved)
      state.set(resolved)
      unsaved.set(null)
    } catch (error) {
      unsaved.set({ base, error: error instanceof Error ? error.message : String(error) })
    }
  }
  const write = (draft: Draft, files: readonly Attachment[], base = unsaved.get()?.base ?? state.get()) => {
    state.set({ draft, files })
    save(base)
  }
  const ensureSaved = () => {
    const pending = unsaved.get()
    if (!pending) return
    save(pending.base)
    const failed = unsaved.get()
    if (failed) throw new Error(failed.error)
  }
  return {
    state,
    uploads,
    unsaved,
    ensureSaved,
    retrySave: (pending: Unsaved) => {
      if (pending === unsaved.get()) save(pending.base, pending.conflict)
    },
    discardUnsaved: (shown: Content) => {
      if (!unsaved.get() || state.get() !== shown) return
      state.set(read())
      unsaved.set(null)
    },
    edit: (draft: Draft) => write(draft, state.get().files),
    // The transcript can arrive before another window's storage event.
    // Keep the original chips and recheck even a text-only draft on disk.
    dictate: (words: string) => {
      const current = state.get()
      const { draft, files } = current
      const text = outgoing(draft).text
      const space = text && !/\s$/.test(text) ? ' ' : ''
      const next = insertText(draft, draftLength(draft), space + words)
      state.set({ draft: next, files })
      save(unsaved.get()?.base ?? current, undefined, true)
    },
    files: (update: (files: readonly Attachment[]) => readonly Attachment[]) => {
      // An upload may finish before a storage event for another window's edit.
      ensureSaved()
      const latest = read()
      const files = update(latest.files)
      persist({ draft: latest.draft, files })
      state.set({ draft: latest.draft, files })
    },
    clearFiles: (sent: readonly Attachment[]) => {
      ensureSaved()
      const latest = read()
      if (
        uploads.state.get().length ||
        latest.files.length !== sent.length ||
        sent.some((file, index) => latest.files[index]?.id !== file.id)
      ) {
        state.set(latest)
        throw new Error('The draft changed. Review it before sending.')
      }
      if (!sent.length) return
      drafts.write(key, latest.draft)
      state.set({ draft: latest.draft, files: NONE })
    },
    clear: () => {
      // A failed send preparation leaves the visible prompt available for retry.
      if (uploads.state.get().length) throw new Error('The draft changed. Review it before sending.')
      ensureSaved()
      const current = state.get()
      if (!drafts.discardIfCurrent(key, current.draft, current.files)) {
        state.set(read())
        throw new Error('The draft changed. Review it before sending.')
      }
      state.set({ draft: emptyDraft, files: NONE })
    },
    restore: (sent: Draft, files: readonly Attachment[]) => {
      const pending = unsaved.get()
      const current = pending ? state.get() : read()
      const kept = current.files.filter(item => !files.some(file => file.id === item.id))
      write(
        { segments: [...sent.segments, ...current.draft.segments] },
        [...files, ...kept],
        pending?.base ?? current,
      )
    },
    restoreOnce: (scope: string, request: string, draft: Draft, files: readonly Attachment[]) => {
      if (scope !== key) return false
      ensureSaved()
      drafts.restore(key, request, draft, files)
      state.set(read())
      return true
    },
    moved: (next: string) => {
      ensureSaved()
      drafts.move(key, next)
      key = next
    },
    refresh: (changed: string) => {
      if (changed === draftStorageKey(key) && !unsaved.get()) state.set(read())
    },
  }
}

export type ComposerBuffer = ReturnType<typeof createBuffer>
