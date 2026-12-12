/** File previews belong to a chat. A pin makes that file available to the
 * other chats of the same profile. Only the file names and selection survive
 * a restart. Edits are kept separately and never written to local storage. */
import { isProfileId, s } from '@hermes/desktop-ipc'
import type { KeyValue } from '../core/kv'
import { createStore } from '../core/store'
import type { ChatTab } from '../panes/tabs'

type Chat = Pick<ChatTab, 'key' | 'profile'>
interface FileTab extends Chat {
  readonly path: string
  readonly pinned: boolean
}
interface Selection extends Chat {
  readonly path: string
  readonly opener?: string | null
}
interface Files {
  readonly tabs: readonly FileTab[]
  readonly selections: readonly Selection[]
}

const filePath = s.string({ max: 4096, pattern: /^(?:\/|[a-z]:[\\/]|\\\\)[^\0]*$/i })
const owner = { key: s.string({ min: 1 }), profile: s.brand(s.string(), isProfileId, 'profile') }
const savedFiles = s.object({
  tabs: s.array(s.object({ ...owner, path: filePath, pinned: s.boolean })),
  selections: s.array(s.object({ ...owner, path: filePath })),
})

const owns = (chat: Chat, item: Chat) => item.profile === chat.profile && item.key === chat.key

/** A pinned file can already be open in the focused chat. Show it once. */
export const fileStrip = (files: Files, chat: Chat) => {
  const visible = new Map<string, FileTab>()
  for (const item of files.tabs) {
    if (item.profile !== chat.profile) continue
    if (item.pinned || (owns(chat, item) && !visible.has(item.path))) visible.set(item.path, item)
  }
  const tabs = [...visible.values()]
  const selection = files.selections.find(item => owns(chat, item))
  const active = (selection && visible.get(selection.path)) ?? tabs[0]
  return { tabs, active, opener: selection?.opener }
}

const select = (files: Files, chat: Chat, path: string | undefined, opener: string | null = null) => {
  const selections = files.selections.filter(item => !owns(chat, item))
  if (path) selections.push({ key: chat.key, profile: chat.profile, path, opener })
  return { tabs: files.tabs, selections }
}

export const createFileTabs = (saved?: {
  kv: KeyValue
  key: string
  profiles: ReadonlySet<string>
  awaitingRoster?: boolean
}) => {
  let pending: Files | null = null
  const known = (item: Chat) => saved?.profiles.has(item.profile)
  const restore = (): Files => {
    const raw = saved?.kv.get(saved.key)
    const result = raw ? s.parseJsonText(savedFiles, raw) : null
    if (!saved || !result?.ok) return { tabs: [], selections: [] }
    if (saved.awaitingRoster)
      pending = {
        tabs: result.value.tabs.filter(item => !known(item)),
        selections: result.value.selections.filter(item => !known(item)),
      }
    return {
      tabs: result.value.tabs.filter(known),
      selections: result.value.selections.filter(known),
    }
  }
  const state = createStore(restore())
  if (saved)
    state.subscribe(() => {
      const current = state.get()
      // An explicit open wins over a parked preview, even if the user
      // subsequently closes it before the inventory is available.
      if (pending)
        pending = {
          tabs: pending.tabs.filter(
            old => !current.tabs.some(next => owns(next, old) && next.path === old.path),
          ),
          selections: pending.selections.filter(old => !current.selections.some(next => owns(next, old))),
        }
      const tabs = pending ? [...current.tabs, ...pending.tabs] : current.tabs
      const selections = pending ? [...current.selections, ...pending.selections] : current.selections
      if (!tabs.length) return saved.kv.remove(saved.key)
      saved.kv.set(
        saved.key,
        JSON.stringify({
          tabs,
          selections: selections.map(({ key, profile, path }) => ({ key, profile, path })),
        }),
      )
    })
  const restoreProfiles = () => {
    if (!pending) return
    const old = pending
    pending = null
    state.update(current => ({
      tabs: [...current.tabs, ...old.tabs.filter(known)],
      selections: [...current.selections, ...old.selections.filter(known)],
    }))
  }
  const open = (chat: Chat, path: string) => {
    const current = state.get()
    const { tabs, active } = fileStrip(current, chat)
    if (active?.path === path) return
    if (tabs.some(item => item.path === path)) return state.set(select(current, chat, path))
    const added = { key: chat.key, profile: chat.profile, path, pinned: false }
    state.set(select({ ...current, tabs: [...current.tabs, added] }, chat, path, active?.path))
  }
  const pin = (chat: Chat, path: string) => {
    const current = state.get()
    const item = fileStrip(current, chat).tabs.find(tab => tab.path === path)
    if (!item) return
    state.set({
      ...current,
      tabs: current.tabs.toSpliced(current.tabs.indexOf(item), 1, { ...item, pinned: !item.pinned }),
    })
  }
  const close = (chat: Chat, closing: ReadonlySet<string>) => {
    const current = state.get()
    const { tabs, active, opener } = fileStrip(current, chat)
    if (!active || !closing.size) return
    const remaining = tabs.filter(item => !closing.has(item.path))
    const next = current.tabs.filter(
      item => !(item.profile === chat.profile && (item.pinned || owns(chat, item)) && closing.has(item.path)),
    )
    const keep = remaining.find(item => item === active)
    const neighbor =
      remaining.find(item => item.path === opener) ?? remaining[tabs.indexOf(active)] ?? remaining.at(-1)
    const selections = current.selections.filter(
      item =>
        item.profile !== chat.profile ||
        !closing.has(item.path) ||
        next.some(tab => tab.path === item.path && owns(item, tab)),
    )
    state.set(
      select(
        { tabs: next, selections },
        chat,
        (keep ?? neighbor)?.path,
        keep && opener && !closing.has(opener) ? opener : null,
      ),
    )
  }
  const promote = (from: Chat, into: Chat) => {
    if (from.profile !== into.profile) return
    const { tabs, selections } = state.get()
    const move = <T extends Chat>(item: T) => (owns(from, item) ? { ...item, key: into.key } : item)
    if (tabs.some(item => owns(from, item)) || selections.some(item => owns(from, item)))
      state.set({ tabs: tabs.map(move), selections: selections.map(move) })
  }
  const forget = (chat: Chat) => {
    state.update(old => ({
      tabs: old.tabs.filter(item => item.pinned || !owns(chat, item)),
      selections: old.selections.filter(item => !owns(chat, item)),
    }))
  }
  const changeProfile = (from: string, to: string | undefined, rename: (key: string) => string | null) => {
    const update = <T extends Chat>(item: T): T[] => {
      if (item.profile !== from) return [item]
      const key = rename(item.key)
      return key && to ? [{ ...item, key, profile: to }] : []
    }
    const { tabs, selections } = state.get()
    if (tabs.some(item => item.profile === from) || selections.some(item => item.profile === from))
      state.set({ tabs: tabs.flatMap(update), selections: selections.flatMap(update) })
  }
  const moved = (profile: string, source: string, target: string | null) => {
    const change = (path: string) => {
      if (path === source) return target
      if (path.startsWith(source + '/') || (!source.startsWith('/') && path.startsWith(source + '\\')))
        return target === null ? null : target + path.slice(source.length)
      return path
    }
    state.update(old => ({
      tabs: old.tabs.flatMap(item => {
        const path = item.profile === profile ? change(item.path) : item.path
        return path ? [{ ...item, path }] : []
      }),
      selections: old.selections.flatMap(item => {
        if (item.profile !== profile) return [item]
        const path = change(item.path)
        return path ? [{ ...item, path, opener: item.opener ? change(item.opener) : null }] : []
      }),
    }))
  }
  return { state, open, pin, close, promote, forget, moved, changeProfile, restoreProfiles }
}
