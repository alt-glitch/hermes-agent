/** File drafts stay in the window and in their owning profile. Reopening a file
 * recovers the draft and its original bytes for conflict detection. */
import { createStore } from '../core/store'

export interface Edit {
  readonly original: string
  readonly text: string
  readonly state: 'editing' | 'saving' | 'conflict'
}

const editKey = (profile: string, path: string) => profile + '\0' + path

export const createEdits = () => {
  const drafts = createStore<ReadonlyMap<string, Edit>>(new Map())
  const write = (key: string, edit: Edit | null) =>
    drafts.update(old => {
      const next = new Map(old)
      if (edit === null) next.delete(key)
      else next.set(key, edit)
      return next
    })
  return { drafts, key: editKey, write }
}
