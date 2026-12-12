/** File drafts stay in the window and in their owning profile. Reopening a file
 * recovers the draft and its original bytes for conflict detection. */
import { createStore } from '../core/store'

export interface Edit {
  readonly original: string
  readonly text: string
  readonly state: 'editing' | 'saving' | 'conflict'
  /** Overwrite is consent to replace this particular version. */
  readonly observed?: string
}

const editKey = (profile: string, path: string) => profile + '\0' + path

export const pendingEdits = (drafts: ReadonlyMap<string, Edit>) =>
  [...drafts]
    .filter(([, edit]) => edit.state === 'saving' || edit.text !== edit.original)
    .map(([key, edit]) => {
      const border = key.indexOf('\0')
      return { key, edit, profile: key.slice(0, border), path: key.slice(border + 1) }
    })

const within = (key: string, root: string) =>
  key === root || key.startsWith(root + '/') || (!root.includes('\0/') && key.startsWith(root + '\\'))

export const createEdits = () => {
  const drafts = createStore<ReadonlyMap<string, Edit>>(new Map())
  const saving = new Map<string, Promise<void>>()
  const moving = new Set<string>()
  const busy = (key: string) => [...moving].some(root => within(key, root))
  const under = (root: string) => [...drafts.get().keys()].find(key => within(key, root))
  const write = (key: string, edit: Edit | null) =>
    drafts.update(old => {
      if (edit && !old.has(key) && busy(key)) return old
      const next = new Map(old)
      if (edit === null) next.delete(key)
      else next.set(key, edit)
      return next
    })

  const change = (key: string, text: string) => {
    const current = drafts.get().get(key)
    if (current) write(key, { ...current, text })
  }

  // A successful write acknowledges only the bytes sent. Keystrokes arriving
  // during the write stay dirty against the newly saved version.
  const save = async (key: string, commit: (draft: Edit) => Promise<string | null>) => {
    const original = drafts.get().get(key)
    if (!original || saving.has(key) || busy(key) || original.text === original.original) return
    write(key, { ...original, state: 'saving' })
    const persist = async () => {
      try {
        const conflict = await commit(original)
        const latest = drafts.get().get(key)
        if (!latest) return
        if (conflict !== null) write(key, { ...latest, state: 'conflict', observed: conflict })
        else
          write(
            key,
            latest.text === original.text
              ? null
              : { original: original.text, text: latest.text, state: 'editing' },
          )
      } catch (error) {
        const latest = drafts.get().get(key)
        if (latest) write(key, { ...latest, state: 'editing' })
        throw error
      }
    }
    const done = persist()
    saving.set(key, done)
    try {
      await done
    } finally {
      saving.delete(key)
    }
  }

  /** Reserve both names until the host confirms a rename. Wait for earlier
   * writes and move the latest draft, even if its editor has since unmounted. */
  const move = async (
    profile: string,
    source: string,
    target: string | null,
    perform: () => Promise<void>,
  ) => {
    const from = editKey(profile, source)
    const to = target === null ? null : editKey(profile, target)
    if (to === from) return true
    const roots = to === null ? [from] : [from, to]
    if (roots.some(root => busy(root) || [...moving].some(path => within(path, root)))) return false
    if (under(to ?? from)) return false // don't trash a draft or overwrite a second one
    for (const root of roots) moving.add(root)
    try {
      await Promise.all([...saving].filter(([key]) => within(key, from)).map(([, done]) => done))
      await perform()
      if (to !== null && under(from)) {
        const next = new Map(drafts.get())
        for (const [key, draft] of drafts.get()) {
          if (!within(key, from)) continue
          next.delete(key)
          next.set(to + key.slice(from.length), draft)
        }
        drafts.set(next)
      }
      return true
    } finally {
      for (const root of roots) moving.delete(root)
    }
  }
  // Only the initiating profile's drafts under an approved rename will
  // move. Every other draft still needs the old path or the destination.
  const paths = (movingRoot?: string) =>
    [...drafts.get().keys()]
      .filter(key => !movingRoot || !within(key, movingRoot))
      .map(key => key.slice(key.indexOf('\0') + 1))
  return { drafts, key: editKey, write, change, under, save, move, paths }
}
