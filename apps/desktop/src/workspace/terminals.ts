/** A window keeps each shell until the user closes its tab. Hiding the panel,
 * switching profiles and changing look don't stop or restart a process. */
import type { JsonObject, Process } from '@hermes/wire'
import { isProfileId, s } from '@hermes/desktop-ipc'
import type { LiveSession } from '../session/live'
import type { Services } from '../app/services'
import { owner, ownerKey } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createStore, type Store } from '../core/store'
import { samePath } from './project'
import { MAX_REVIVE_CHARS } from './terminal-revive'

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
  /** The screens a user shell last showed (main's revive buffer), written back above it on the next
   * launch. Empty for a job monitor and for a shell that never ran a command. */
  readonly revive: Store<string>
  focus?: () => void
  shortcut?: (command: 'close-tab' | 'reload') => boolean
  read?: (start?: number, count?: number) => JsonObject
  readonly id: number
  readonly profile: string
  // Labels and cwd change without replacing the tab that owns a running PTY.
  readonly details: Store<ShellDetails>
}

interface Deck {
  readonly tabs: readonly TerminalTab[]
  readonly current: TerminalTab | null
  readonly opener: TerminalTab | null
  readonly visible: boolean
  readonly focusOnShow: boolean
}

interface SavedTerminals {
  readonly kv: KeyValue
  readonly home: string
  readonly profiles: ReadonlySet<string>
  readonly awaitingRoster?: boolean
}

const snapshot = s.object({
  selected: s.number({ int: true, min: 0 }),
  tabs: s.array(
    s.object({
      profile: s.brand(s.string(), isProfileId, 'profile'),
      cwd: s.nullable(s.string({ min: 1, max: 4096 })),
      name: s.string(),
      shell: s.string(),
      revive: s.optional(s.string({ max: MAX_REVIVE_CHARS })),
    }),
  ),
})

/** Only the main local window saves user-created tabs. No process IDs, shell input or job monitors
 * enter localStorage; a user shell's last screens do, capped and cleaned as main keeps them
 * (terminal-revive.ts), so a relaunch shows the history above the fresh shell. */
export const createTerminals = (saved?: SavedTerminals) => {
  let serial = 0
  const key = saved ? 'hermes.desktop.terminals.v1:' + ownerKey(owner('local', saved.home)) : ''
  const make = (profile: string, info: ShellDetails, process?: ProcessTab, history = ''): TerminalTab => {
    const details = createStore(info)
    const revive = createStore(process ? '' : history)
    const tab = { id: ++serial, profile, details, revive, ...(process ? { process } : {}) }
    if (saved && !process) {
      const save = () => {
        if (state.get().tabs.includes(tab)) persist()
      }
      details.subscribe(save)
      revive.subscribe(save)
    }
    return tab
  }
  let pending: s.Infer<typeof snapshot>['tabs'] = []
  const restore = (): Deck => {
    const empty = { tabs: [], current: null, opener: null, visible: false, focusOnShow: false }
    if (!saved) return empty
    const raw = saved.kv.get(key)
    if (!raw) return empty
    const result = s.parseJsonText(snapshot, raw)
    if (!result.ok) return empty
    if (saved.awaitingRoster) pending = result.value.tabs.filter(tab => !saved.profiles.has(tab.profile))
    const entries = result.value.tabs.map(({ profile, cwd, name, shell, revive }) =>
      saved.profiles.has(profile) ? make(profile, { cwd, name, shell }, undefined, revive) : null,
    )
    const tabs = entries.filter(item => item !== null)
    return { ...empty, tabs, current: entries[result.value.selected] ?? tabs[0] ?? null }
  }
  const state = createStore<Deck>(restore())
  function persist() {
    if (!saved) return
    const { tabs, current } = state.get()
    const users = tabs.filter(tab => !tab.process)
    if (!users.length && !pending.length) return saved.kv.remove(key)
    saved.kv.set(
      key,
      JSON.stringify({
        selected: current ? Math.max(0, users.indexOf(current)) : 0,
        tabs: [
          ...users.map(({ profile, details, revive }) => {
            const { cwd, name, shell } = details.get()
            const history = revive.get()
            return history ? { profile, cwd, name, shell, revive: history } : { profile, cwd, name, shell }
          }),
          ...pending,
        ],
      }),
    )
  }
  if (saved) state.subscribe(persist)
  // Restoring a remembered shell only adds its tab. A user must choose it to start a PTY.
  const restoreProfiles = () => {
    if (!saved || !pending.length) return
    const rows = pending
      .filter(tab => saved.profiles.has(tab.profile))
      .map(({ profile, revive, ...details }) => make(profile, details, undefined, revive))
    pending = []
    state.update(old => ({ ...old, tabs: [...old.tabs, ...rows], current: old.current ?? rows[0] ?? null }))
  }
  const select = (tab: TerminalTab) =>
    state.update(old =>
      old.tabs.includes(tab)
        ? {
            ...old,
            current: tab,
            opener: old.current === tab ? old.opener : null,
            visible: true,
            focusOnShow: true,
          }
        : old,
    )
  // A folder change is passive. Only a mounted console can follow it. In
  // particular, visiting a project never launches a restored shell.
  const follow = (profile: string, cwd: string) => {
    const matches = (tab: TerminalTab) =>
      tab.profile === profile && !!tab.focus && !tab.process && samePath(tab.details.get().cwd, cwd)
    state.update(old => {
      if (old.current && matches(old.current)) return old
      const current = old.tabs.find(matches)
      return current ? { ...old, current, opener: null, focusOnShow: false } : old
    })
  }
  const hide = () => state.update(old => ({ ...old, visible: false }))
  // Chat navigation can bring back a mounted console. Never launch a
  // dormant shell, focus the keyboard, or reveal another chat's job monitor.
  const restoreVisibility = (profile: string, show: boolean) => {
    const mounted = (tab: TerminalTab) => tab.profile === profile && !tab.process && !!tab.focus
    state.update(old => {
      const current = show && (old.current && mounted(old.current) ? old.current : old.tabs.find(mounted))
      if (!current) return old.visible ? { ...old, visible: false } : old
      if (old.visible && old.current === current) return old
      return { ...old, visible: true, current, opener: null, focusOnShow: false }
    })
  }
  const create = (profile: string, cwd: string | null, process?: ProcessTab) => {
    if (process) {
      const existing = state
        .get()
        .tabs.find(tab => tab.process?.live === process.live && tab.process.job.id === process.job.id)
      if (existing) return select(existing)
    }
    const current = make(profile, { cwd, shell: '', name: '' }, process)
    state.update(old => ({
      tabs: [...old.tabs, current],
      current,
      opener: old.current?.profile === profile ? old.current : null,
      visible: true,
      focusOnShow: true,
    }))
  }
  const close = (tab: TerminalTab, scope: 'one' | 'others' | 'all' = 'one') => {
    state.update(old => {
      if (!old.tabs.includes(tab)) return old
      const tabs = old.tabs.filter(
        item =>
          item.profile !== tab.profile ||
          (scope === 'one' ? item !== tab : scope === 'others' && item === tab),
      )
      const opener = old.opener && tabs.includes(old.opener) ? old.opener : null
      if (!old.current || tabs.includes(old.current)) return { ...old, tabs, opener }
      const choices = tabs.filter(item => item.profile === tab.profile)
      const current = opener ?? choices.find(item => item.id > tab.id) ?? choices.at(-1) ?? null
      return { tabs, current, opener: null, visible: old.visible && current !== null, focusOnShow: true }
    })
  }
  const cycle = (profile: string, step: number) => {
    const { current, tabs, visible } = state.get()
    if (!visible || current?.profile !== profile) return
    const choices = tabs.filter(tab => tab.profile === profile)
    const next = choices.at((choices.indexOf(current) + step) % choices.length)
    if (next) select(next)
  }
  return { state, create, close, select, hide, cycle, follow, restoreVisibility, restoreProfiles }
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
  const local = backends.connection === 'local'
  if (!local && !backends.terminal) return
  const route = chat.get()
  if (route.kind === 'session' && (route.owner?.connection ?? 'local') !== backends.connection) return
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
  // A URL or cloud gateway has no shell transport. Its device terminal never inherits
  // a remote folder, even if a folder with that name also exists on this machine.
  if (!local && !backends.terminal?.ssh) return deck.create(profile, null)
  if (route.kind === 'new-chat') return deck.create(profile, workspace.directory())
  const live = conversations.peek(profile, route.session)
  const stored =
    live?.transcript.get().header ??
    sessions(profile)
      .state.get()
      .value?.sessions.find(row => row.id === route.session)
  deck.create(profile, stored?.cwd ?? live?.initialCwd ?? null)
}
