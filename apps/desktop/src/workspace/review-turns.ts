/** Last turn compares the checkout to HEAD when a turn began. Background
 * chats and split panes capture their own folders even with Review closed.
 * Reading Git never blocks a turn. Keep only the last eight roots, as on main. */
import type { FileEdit } from '@hermes/wire'
import { createStore, type Store } from '../core/store'
import type { ChatTab } from '../panes/tabs'

interface Turn {
  readonly serial: number
  readonly running: boolean
  /** Undefined while Git is resolving, null for an unborn or non-repository folder. */
  readonly base: string | null | undefined
}

const keyOf = (profile: string, cwd: string) => JSON.stringify([profile, cwd])

export const createReviewTurns = (head: ((cwd: string) => Promise<string | null>) | null) => {
  // Revealing a file unmounts Review. The commit text stays with its chat
  // and working folder, never in another project's commit box.
  const messages = new WeakMap<ChatTab, Map<string, Store<string>>>()
  const commitMessage = (tab: ChatTab, cwd: string) => {
    const drafts = messages.get(tab) ?? new Map<string, Store<string>>()
    messages.set(tab, drafts)
    const message = drafts.get(cwd) ?? createStore('')
    drafts.set(cwd, message)
    return message
  }
  const reveal = createStore<{
    readonly tab: string
    readonly cwd: string
    readonly path: string | null
  } | null>(null)
  const request = (tab: string, cwd: string, edit: FileEdit | null) => {
    if (!head || !cwd || (edit && !edit.host_path)) return false
    reveal.set({ tab, cwd, path: edit?.path ?? null })
    return true
  }
  const state = createStore<ReadonlyMap<string, Turn>>(new Map())
  let serial = 0
  const started = (profile: string, cwd: string) => {
    if (!head || !cwd) return undefined
    const key = keyOf(profile, cwd)
    const mine = ++serial
    const next = new Map(state.get())
    next.delete(key)
    next.set(key, { serial: mine, running: true, base: undefined })
    if (next.size > 8) next.delete(next.keys().next().value ?? '')
    state.set(next)
    const update = (patch: Partial<Pick<Turn, 'running' | 'base'>>) => {
      const entries = state.get()
      const current = entries.get(key)
      if (current?.serial !== mine) return
      state.set(new Map(entries).set(key, { ...current, ...patch }))
    }
    void head(cwd).then(
      base => update({ base }),
      () => update({ base: null }),
    )
    return () => update({ running: false })
  }
  return { state, started, keyOf, reveal, request, commitMessage }
}
