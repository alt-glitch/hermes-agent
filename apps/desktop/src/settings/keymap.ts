/**
 * The app's key bindings as data: every action a user can bind, its group, and its default
 * chords (main's defaults, `Mod` is Ctrl on Linux and Windows, Cmd on macOS). Fixed rows are
 * keys the composer and terminal handle themselves; they are listed, not rebindable. A user's own
 * bindings are a preference (`hermes.desktop.keybinds`): action id -> chords, `[]` for unbound.
 * The keyboard handler and this settings page read the same table.
 */

import type { Label } from './catalog'

/** One chord: keys pressed together, in display order (`['Mod', 'Shift', 'M']`). */
export type Chord = readonly string[]

export type KeyGroup = 'composer' | 'profiles' | 'session' | 'navigation' | 'view'

export interface KeyAction {
  readonly id: string
  readonly group: KeyGroup
  readonly chords: readonly Chord[]
  /** Listed for reference; the key is handled where it is pressed and cannot be rebound. */
  readonly fixed?: boolean
  /** Bound and counted, but not listed (the shortcut that opens this list). */
  readonly hidden?: boolean
  /** The label, when it is not the catalog's `keybinds.actions.<id>`. */
  readonly label?: Label
}

export const KEYBINDS_PREF = 'hermes.desktop.keybinds'

const bind = (group: KeyGroup, id: string, ...chords: Chord[]): KeyAction => ({ id, group, chords })
const fixed = (group: KeyGroup, id: string, chord: Chord, label?: Label): KeyAction =>
  label === undefined
    ? { id, group, chords: [chord], fixed: true }
    : { id, group, chords: [chord], fixed: true, label }
const slots = (group: KeyGroup, prefix: string, from: number, keys: (n: number) => Chord): KeyAction[] =>
  Array.from({ length: 9 }, (_, i) => bind(group, `${prefix}.${from + i}`, keys(i + 1)))

export const KEY_ACTIONS: readonly KeyAction[] = [
  { id: 'keybinds.openPanel', group: 'navigation', chords: [['Mod', '/']], hidden: true },
  bind('composer', 'composer.focus', ['/'], ['↵']),
  bind('composer', 'composer.modelPicker', ['Mod', 'Shift', 'M']),
  bind('composer', 'composer.voice', ['Mod', 'Alt', 'V']),
  bind('composer', 'composer.dictate', ['Mod', 'Shift', 'D']),
  bind('composer', 'composer.reasoningUp'),
  bind('composer', 'composer.reasoningDown'),
  fixed('composer', 'composer.send', ['↵']),
  fixed('composer', 'composer.newline', ['Shift', '↵']),
  fixed('composer', 'composer.steer', ['↵']),
  fixed('composer', 'composer.queue', ['Mod', '↵']),
  fixed('composer', 'composer.sendQueued', ['Mod', 'Shift', 'K']),
  fixed('composer', 'composer.mention', ['@']),
  fixed('composer', 'composer.slash', ['/']),
  fixed('composer', 'composer.help', ['?']),
  fixed('composer', 'composer.history', ['↑', '↓']),
  fixed('composer', 'composer.cancel', ['Esc']),
  fixed('composer', 'composer.focusAlt', ['Mod', 'L'], 'keybinds.actions.composer.focus'),
  bind('profiles', 'profile.default', ['Mod', 'D']),
  ...slots('profiles', 'profile.switch', 1, n => ['Mod', String(n)]),
  ...slots('profiles', 'profile.switch', 10, n => ['Mod', 'Alt', String(n)]),
  bind('profiles', 'profile.next', ['Mod', 'Shift', ']']),
  bind('profiles', 'profile.prev', ['Mod', 'Shift', '[']),
  bind('profiles', 'profile.toggleAll', ['Mod', 'Shift', '0']),
  bind('profiles', 'profile.create'),
  bind('session', 'session.new', ['Mod', 'N']),
  bind('session', 'session.newTab', ['Mod', 'T']),
  bind('session', 'session.newWindow', ['Mod', 'Shift', 'N']),
  bind('session', 'session.next', ['Mod', '⇥'], ['Mod', 'PgDn']),
  bind('session', 'session.prev', ['Mod', 'Shift', '⇥'], ['Mod', 'PgUp']),
  ...slots('session', 'session.slot', 1, n => ['Mod', String(n)]),
  bind('session', 'session.focusSearch', ['Mod', 'Shift', 'F']),
  bind('session', 'session.togglePin'),
  bind('session', 'conversation.scrollPageUp', ['PgUp']),
  bind('session', 'conversation.scrollPageDown', ['PgDn']),
  bind('session', 'session.archive'),
  bind('session', 'workspace.newWorktree', ['Mod', 'Shift', 'B']),
  bind('session', 'workspace.openFolder', ['Mod', 'O']),
  bind('navigation', 'nav.commandPalette', ['Mod', 'K'], ['Mod', 'P']),
  bind('navigation', 'nav.commandCenter', ['Mod', '.']),
  bind('navigation', 'nav.settings', ['Mod', ',']),
  bind('navigation', 'nav.profiles'),
  bind('navigation', 'nav.capabilities'),
  bind('navigation', 'nav.messaging'),
  bind('navigation', 'nav.artifacts'),
  bind('navigation', 'nav.cron'),
  bind('navigation', 'nav.agents'),
  ...slots('view', 'view.tabSlot', 1, n => ['Mod', String(n)]),
  bind('view', 'view.toggleSidebar', ['Mod', 'B']),
  bind('view', 'view.cycleSidebarGrouping'),
  bind('view', 'view.toggleRightSidebar', ['Mod', 'J']),
  bind('view', 'view.toggleStatusbar', ['Mod', 'Shift', 'S']),
  bind('view', 'view.toggleTabStrip', ['Mod', 'Alt', 'T']),
  bind('view', 'view.toggleProfileRail'),
  bind('view', 'view.toggleSimpleMode'),
  bind('view', 'view.toggleReview', ['Mod', 'G']),
  bind('view', 'view.showFiles'),
  bind('view', 'view.showBrowser', ['Mod', 'Shift', 'L']),
  bind('view', 'view.toggleHud', ['Mod', 'Shift', 'H']),
  bind('view', 'view.showTerminal', ['Mod', '`']),
  bind('view', 'view.newTerminal', ['Mod', 'Shift', '`']),
  bind('view', 'view.nextTerminal', ['Mod', 'Shift', '↓']),
  bind('view', 'view.prevTerminal', ['Mod', 'Shift', '↑']),
  bind('view', 'view.closeTerminal', ['Mod', 'Shift', 'W']),
  bind('view', 'view.flipPanes', ['Mod', '\\']),
  bind('view', 'view.closeTab', ['Mod', 'W']),
  bind('view', 'view.reopenTab', ['Mod', 'Shift', 'T']),
  bind('view', 'view.findInPage', ['Mod', 'F']),
  bind('view', 'view.findNext'),
  bind('view', 'view.findPrevious'),
  bind('view', 'appearance.toggleMode', ['Shift', 'X']),
  {
    id: 'layout.toggleEdit',
    group: 'view',
    chords: [['Mod', 'Shift', '\\']],
    label: { literal: 'Toggle layout edit mode' },
  },
  fixed('view', 'view.selectionToComposer', ['Mod', 'L']),
  fixed('view', 'view.terminalCopy', ['Mod', 'Shift', 'C']),
  fixed('view', 'view.terminalPaste', ['Mod', 'Shift', 'V']),
  fixed('view', 'hud.snapToPointer', ['Mod', 'Shift', 'G']),
]

export const KEY_GROUPS: readonly KeyGroup[] = ['composer', 'profiles', 'session', 'navigation', 'view']

/** A chord as this platform names its keys. */
export const showChord = (chord: Chord, platform: string): readonly string[] =>
  chord.map(key => (key === 'Mod' ? (platform === 'darwin' ? '⌘' : 'Ctrl') : key))

/** The user's bindings over the defaults. */
export const bindingsFrom = (raw: string | undefined): Readonly<Record<string, readonly Chord[]>> => {
  if (raw === undefined) return {}
  try {
    const parsed = JSON.parse(raw) as unknown
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const out: Record<string, readonly Chord[]> = {}
    for (const [id, chords] of Object.entries(parsed as Record<string, unknown>)) {
      if (Array.isArray(chords) && chords.every(c => Array.isArray(c) && c.every(k => typeof k === 'string')))
        out[id] = chords as Chord[]
    }
    return out
  } catch {
    return {}
  }
}
