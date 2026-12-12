/** A window keeps each shell until the user closes its tab. Hiding the panel,
 * switching profiles and changing look don't stop or restart a process. */
import type { JsonObject, Process } from '@hermes/wire'
import type { LiveSession } from '../session/live'
import type { Services } from '../app/services'
import { createStore, type Store } from '../core/store'

interface ProcessTab {
  readonly live: LiveSession
  readonly job: Process
}

export interface TerminalTab {
  readonly process?: ProcessTab
  focus?: () => void
  shortcut?: (command: 'close-tab' | 'reload') => boolean
  read?: (start?: number, count?: number) => JsonObject
  readonly id: number
  readonly profile: string
  readonly opener: number | null
  // Labels and cwd change without replacing the tab that owns a running PTY.
  readonly details: Store<{ cwd: string | null; name: string; shell: string }>
}

interface Deck {
  readonly tabs: readonly TerminalTab[]
  readonly current: TerminalTab | null
  readonly visible: boolean
}

export const createTerminals = () => {
  let serial = 0
  const state = createStore<Deck>({ tabs: [], current: null, visible: false })
  const select = (tab: TerminalTab) =>
    state.update(old => (old.tabs.includes(tab) ? { ...old, current: tab, visible: true } : old))
  const hide = () => state.update(old => ({ ...old, visible: false }))
  const create = (profile: string, cwd: string | null, process?: ProcessTab) => {
    if (process) {
      const existing = state
        .get()
        .tabs.find(tab => tab.process?.live === process.live && tab.process.job.id === process.job.id)
      if (existing) return select(existing)
    }
    const previous = state.get().current
    const current = {
      id: ++serial,
      profile,
      opener: previous?.profile === profile ? previous.id : null,
      details: createStore({ cwd, name: '', shell: '' }),
      ...(process ? { process } : {}),
    }
    state.update(old => ({ tabs: [...old.tabs, current], current, visible: true }))
  }
  const close = (tab: TerminalTab, scope: 'one' | 'others' | 'all' = 'one') => {
    state.update(old => {
      if (!old.tabs.includes(tab)) return old
      const tabs = old.tabs.filter(
        item =>
          item.profile !== tab.profile ||
          (scope === 'one' ? item !== tab : scope === 'others' && item === tab),
      )
      let current = old.current
      if (current && !tabs.includes(current)) {
        const choices = tabs.filter(item => item.profile === tab.profile)
        current =
          choices.find(item => item.id === tab.opener) ??
          choices.find(item => item.id > tab.id) ??
          choices.at(-1) ??
          null
      }
      return { tabs, current, visible: old.visible && current !== null }
    })
  }
  const cycle = (profile: string, step: number) => {
    const { current, tabs, visible } = state.get()
    if (!visible || current?.profile !== profile) return
    const choices = tabs.filter(tab => tab.profile === profile)
    const next = choices.at((choices.indexOf(current) + step) % choices.length)
    if (next) select(next)
  }
  return { state, create, close, select, hide, cycle }
}

export const readLines = (
  total: number,
  rows: number,
  base: number,
  cursor: number,
  line: (index: number) => string,
  start?: number,
  count?: number,
) => {
  const from = Math.max(0, Math.min(total, start ?? base))
  const to = Math.min(total, from + Math.max(1, count ?? rows))
  const text = Array.from({ length: to - from }, (_, i) => line(i + from))
    .join('\n')
    .trimEnd()
  return { start: from, end: to, total_lines: total, viewport_rows: rows, cursor_row: cursor, text }
}

export type TerminalAction = 'toggle' | 'new' | 'next' | 'previous' | 'close'

export const terminalAction = (services: Services, action: TerminalAction): void => {
  const { workspace, backends, chat, conversations, sessions } = services
  if (backends.connection !== 'local') return
  const route = chat.get()
  if (route.kind === 'session' && route.owner && route.owner.connection !== 'local') return
  const profile =
    (route.kind === 'session' ? route.owner?.profile : workspace.draftProfile.get()) ?? backends.home()
  const deck = workspace.terminals
  const { tabs, current, visible } = deck.state.get()
  if (action === 'close') {
    if (visible && current?.profile === profile) deck.close(current)
    return
  }
  if (action === 'next' || action === 'previous') return deck.cycle(profile, action === 'next' ? 1 : -1)
  if (action === 'toggle') {
    if (visible && current?.profile === profile) return deck.hide()
    const existing = current?.profile === profile ? current : tabs.findLast(item => item.profile === profile)
    if (existing) return deck.select(existing)
  }
  if (route.kind === 'new-chat') return deck.create(profile, workspace.directory())
  const live = conversations.peek(profile, route.session)
  const stored =
    live?.transcript.get().header ??
    sessions(profile)
      .state.get()
      .value?.sessions.find(row => row.id === route.session)
  deck.create(profile, stored?.cwd ?? live?.initialCwd ?? null)
}
