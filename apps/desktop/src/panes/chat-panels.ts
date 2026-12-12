/** A chat remembers its tools. The width and split geometry belong to the
 * window. Switching chats never starts a shell or transfers a browser guest. */
import { s } from '@hermes/desktop-ipc'
import type { KeyValue } from '../core/kv'
import type { ReadStore } from '../core/store'
import type { createTerminals } from '../workspace/terminals'
import type { createLayout, Side } from './layout'
import type { ChatTab, ChatDeck } from './tabs'

type Layout = ReturnType<typeof createLayout>
interface Tools {
  readonly side: Side
  readonly terminal: boolean
}

const limit = 256
const savedPanels = s.array(
  s.object({ key: s.string({ min: 1 }), side: s.nullable(s.literal('files', 'review')) }),
)

export const createChatPanels = (storage?: { kv: KeyValue; key: string }) => {
  const choices = new Map<string, Tools>()
  const raw = storage?.kv.get(storage.key)
  const parsed = raw ? s.parseJsonText(savedPanels, raw) : null
  if (parsed?.ok)
    for (const { key, side } of parsed.value.slice(-limit)) choices.set(key, { side, terminal: false })

  const save = () => {
    if (!storage) return
    const values = Array.from(choices, ([key, { side }]) => ({
      key,
      side: side === 'files' || side === 'review' ? side : null,
    }))
    storage.kv.set(storage.key, JSON.stringify(values))
  }
  const remember = (key: string, tools: Tools) => {
    choices.delete(key)
    choices.set(key, tools)
    const first = choices.keys().next()
    if (choices.size > limit && !first.done) choices.delete(first.value)
    save()
  }
  const promote = (from: ChatTab, to: ChatTab) => {
    const panels = choices.get(from.key)
    if (!panels) return
    choices.delete(from.key)
    remember(to.key, panels)
  }
  const forget = (key: string) => {
    if (choices.delete(key)) save()
  }

  const bind = (deck: ReadStore<ChatDeck>, layout: Layout, terminals: ReturnType<typeof createTerminals>) => {
    const { side, simple } = layout
    const snapshot = (profile: string): Tools => {
      const { visible, current } = terminals.state.get()
      return { side: side.get(), terminal: visible && current?.profile === profile && !current.process }
    }
    let active = deck.get().active.selected
    let split = deck.get().groups.length > 1
    let temporary = simple.get()
    let applying = false

    const record = () => {
      if (applying || temporary || simple.get()) return
      const tools = snapshot(active.profile)
      const last = choices.get(active.key)
      if (!last || tools.side !== last.side || tools.terminal !== last.terminal) remember(active.key, tools)
    }
    const restore = () => {
      const saved = choices.get(active.key)
      // Only the selected browser guest owns its page. A new chat can inherit
      // the files/review panel and an already running terminal on this profile.
      const current = snapshot(active.profile)
      const tools = saved ?? {
        side: current.side === 'browser' || current.side === 'logs' ? null : current.side,
        terminal: current.terminal,
      }
      applying = true
      try {
        side.set(tools.side)
        terminals.restoreVisibility(active.profile, tools.terminal)
      } finally {
        applying = false
      }
      if (saved || active.route.kind === 'session') remember(active.key, snapshot(active.profile))
    }
    if (!temporary && !split) {
      if (choices.has(active.key)) restore()
      else if (active.route.kind === 'session') record()
    }
    // The same editor buffer survives first send. Hide temporarily remembers
    // its frontmost tool. Closing a tab explicitly does not.
    const hidden = new WeakMap<ChatTab['buffer'], NonNullable<Side>>()
    const toggleSidebar = () => {
      const current = side.get()
      if (current) hidden.set(active.buffer, current)
      side.set(current ? null : (hidden.get(active.buffer) ?? 'files'))
    }
    side.subscribe(() => {
      if (!applying && side.get()) hidden.delete(active.buffer)
      record()
    })
    terminals.state.subscribe(record)
    deck.subscribe(() => {
      const { active: group, groups } = deck.get()
      const sharing = groups.length > 1
      if (active === group.selected && split === sharing) return
      const promoted = active !== group.selected && active.buffer === group.selected.buffer
      active = group.selected
      split = sharing
      if (promoted) return record()
      // Don't move the split divider under a pointer as it crosses the panes.
      if (!split && !temporary && !simple.get()) restore()
    })
    simple.subscribe(() => {
      if (temporary === simple.get()) return
      temporary = simple.get()
      if (temporary) terminals.hide()
      else restore()
    })
    return toggleSidebar
  }
  return { bind, promote, forget }
}
