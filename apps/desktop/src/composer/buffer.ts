/** A composer belongs to its chat, including while another tab is in front.
 * File uploads and refused sends land back here even if its editor has gone. */
import type { Attachment } from '@hermes/wire'
import { createStore, NONE } from '../core/store'
import { emptyDraft, isEmptyDraft, type Draft } from './draft'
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
  type Unsaved = { base: Content; error: string; conflict?: Content }
  const unsaved = createStore<Unsaved | null>(null)
  const persist = ({ draft, files }: Content) => {
    if (isEmptyDraft(draft) && !files.length) drafts.discard(key)
    else drafts.write(key, draft, files)
  }
  // A storage failure leaves the editor ahead of disk. Never adopt an older
  // draft on a late storage event, upload completion or send preparation.
  const save = (base: Content, expected = base) => {
    try {
      if (unsaved.get()) {
        const latest = read()
        if (!matchesDraft(latest, expected.draft, expected.files)) {
          unsaved.set({ base, conflict: latest, error: 'Another window changed this draft.' })
          return
        }
      }
      persist(state.get())
      unsaved.set(null)
    } catch (error) {
      unsaved.set({ base, error: error instanceof Error ? error.message : String(error) })
    }
  }
  const write = (draft: Draft, files: readonly Attachment[]) => {
    const base = unsaved.get()?.base ?? state.get()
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
    edit: (draft: Draft) => write(draft, state.get().files),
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
      const current = state.get()
      write({ segments: [...sent.segments, ...current.draft.segments] }, [...files, ...current.files])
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
