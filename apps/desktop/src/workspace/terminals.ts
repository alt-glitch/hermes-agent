/** A window keeps each shell until the user closes its tab. Hiding the panel,
 * switching profiles and changing look don't stop or restart a process. */
import type { JsonObject, Process } from '@hermes/wire'
import { isProfileId, s } from '@hermes/desktop-ipc'
import type { LiveSession } from '../session/live'
import type { Services } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createStore, type Store } from '../core/store'

interface ProcessTab {
  readonly live: LiveSession
  readonly job: Process
}

interface ShellDetails {
  readonly cwd: string | null
  readonly name: string
  readonly shell: string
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
  readonly details: Store<ShellDetails>
}

interface Deck {
  readonly tabs: readonly TerminalTab[]
  readonly current: TerminalTab | null
  readonly visible: boolean
}

interface SavedTerminals {
  readonly kv: KeyValue
  readonly home: string
  readonly profiles: ReadonlySet<string>
}

const snapshot = s.object({
  selected: s.number({ int: true, min: 0 }),
  tabs: s.array(
    s.object({
      profile: s.brand(s.string(), isProfileId, 'profile'),
      cwd: s.nullable(s.string({ min: 1, max: 4096 })),
      name: s.string(),
      shell: s.string(),
    }),
  ),
})

/** Only the main local window saves user-created tabs. No process IDs,
 * shell input, job monitors or raw terminal output enter localStorage. */
export const createTerminals = (saved?: SavedTerminals) => {
  let serial = 0
  const key = saved ? 'hermes.desktop.terminals.v1:' + ownerKey(owner('local', saved.home)) : ''
  const make = (
    profile: string,
    info: ShellDetails,
    opener: number | null,
    process?: ProcessTab,
  ): TerminalTab => {
    const details = createStore(info)
    const tab = { id: ++serial, profile, details, opener, ...(process ? { process } : {}) }
    if (saved && !process)
      details.subscribe(() => {
        if (state.get().tabs.includes(tab)) persist()
      })
    return tab
  }
  const restore = (): Deck => {
    const empty = { tabs: [], current: null, visible: false }
    if (!saved) return empty
    const raw = saved.kv.get(key)
    if (!raw) return empty
    const result = s.parseJsonText(snapshot, raw)
    if (!result.ok) return empty
    const entries = result.value.tabs.map(({ profile, cwd, name, shell }) =>
      saved.profiles.has(profile) ? make(profile, { cwd, name, shell }, null) : null,
    )
    const tabs = entries.filter(item => item !== null)
    return { tabs, current: entries[result.value.selected] ?? tabs[0] ?? null, visible: false }
  }
  const state = createStore<Deck>(restore())
  function persist() {
    if (!saved) return
    const { tabs, current } = state.get()
    const users = tabs.filter(tab => !tab.process)
    if (!users.length) return saved.kv.remove(key)
    saved.kv.set(
      key,
      JSON.stringify({
        selected: current ? Math.max(0, users.indexOf(current)) : 0,
        tabs: users.map(({ profile, details }) => {
          const { cwd, name, shell } = details.get()
          return { profile, cwd, name, shell }
        }),
      }),
    )
  }
  if (saved) state.subscribe(persist)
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
    const current = make(
      profile,
      { cwd, shell: '', name: '' },
      previous?.profile === profile ? previous.id : null,
      process,
    )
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
