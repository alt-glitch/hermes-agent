/** A composer belongs to its chat, including while another tab is in front.
 * File uploads and refused sends land back here even if its editor has gone. */
import type { Attachment } from '@hermes/wire'
import { createStore, NONE } from '../core/store'
import { emptyDraft, isEmptyDraft, type Draft } from './draft'
import { draftStorageKey, type Drafts } from './drafts'
import { createUploads } from './uploads'

export const createBuffer = (drafts: Drafts, initialKey: string) => {
  let key = initialKey
  const read = () => {
    const saved = drafts.read(key)
    return { draft: saved?.draft ?? emptyDraft, files: saved?.files ?? NONE }
  }
  const state = createStore(read())
  const uploads = createUploads()
  const write = (draft: Draft, files: readonly Attachment[]) => {
    state.set({ draft, files })
    if (isEmptyDraft(draft) && !files.length) drafts.discard(key)
    else drafts.write(key, draft, files)
  }
  return {
    state,
    uploads,
    edit: (draft: Draft) => write(draft, state.get().files),
    files: (update: (files: readonly Attachment[]) => readonly Attachment[]) => {
      // An upload may finish before a storage event for another window's edit.
      const latest = read()
      const files = update(latest.files)
      if (isEmptyDraft(latest.draft) && !files.length) drafts.discard(key)
      else drafts.write(key, latest.draft, files)
      state.set({ draft: latest.draft, files })
    },
    clearFiles: (sent: readonly Attachment[]) => {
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
      drafts.restore(key, request, draft, files)
      state.set(read())
      return true
    },
    moved: (next: string) => {
      drafts.move(key, next)
      key = next
    },
    refresh: (changed: string) => {
      if (changed === draftStorageKey(key)) state.set(read())
    },
  }
}

export type ComposerBuffer = ReturnType<typeof createBuffer>
