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
  bind('view', 'view.toggleProfileRail', ['[']),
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

/** The user's own bindings: action id -> chords, `[]` for unbound. */
export type UserBindings = Readonly<Record<string, readonly Chord[]>>

/** What a binding needs of a key event (a DOM `KeyboardEvent` has all of it). */
export interface KeyPress {
  readonly key: string
  readonly code: string
  readonly ctrlKey: boolean
  readonly metaKey: boolean
  readonly altKey: boolean
  readonly shiftKey: boolean
}

const MODIFIERS: ReadonlySet<string> = new Set(['Mod', 'Ctrl', 'Alt', 'Shift'])

/** Keys named by where they sit, so Ctrl+K is Ctrl+K on an Arabic or Russian layout too. */
const PHYSICAL: Readonly<Record<string, string>> = {
  Comma: ',',
  Period: '.',
  Slash: '/',
  Backslash: '\\',
  BracketLeft: '[',
  BracketRight: ']',
  Backquote: '`',
  Minus: '-',
  Equal: '=',
  Semicolon: ';',
  Quote: "'",
}

/** The table's names for keys the browser spells out. */
const NAMED: Readonly<Record<string, string>> = {
  Enter: '↵',
  Tab: '⇥',
  Escape: 'Esc',
  PageUp: 'PgUp',
  PageDown: 'PgDn',
  ArrowUp: '↑',
  ArrowDown: '↓',
  ArrowLeft: '←',
  ArrowRight: '→',
  ' ': 'Space',
}

const keyName = (press: KeyPress): string => {
  const letter = /^Key([A-Z])$/.exec(press.code)?.[1]
  if (letter !== undefined) return letter
  const digit = /^(?:Digit|Numpad)(\d)$/.exec(press.code)?.[1]
  if (digit !== undefined) return digit
  const physical = PHYSICAL[press.code]
  if (physical !== undefined) return physical
  const named = NAMED[press.key]
  if (named !== undefined) return named
  return press.key.length === 1 ? press.key.toUpperCase() : press.key
}

/**
 * The chord a key press makes on this platform, or null for a lone modifier. `Mod` is Cmd on
 * macOS and Ctrl elsewhere; the other platform key (Ctrl on macOS) is its own modifier, so it
 * never stands in for `Mod`.
 */
export const chordOfPress = (press: KeyPress, platform: string): Chord | null => {
  if (['Control', 'Shift', 'Alt', 'Meta', 'OS', 'AltGraph'].includes(press.key)) return null
  const mac = platform === 'darwin'
  const keys: string[] = []
  if (mac ? press.metaKey : press.ctrlKey) keys.push('Mod')
  if (mac && press.ctrlKey) keys.push('Ctrl')
  if (press.altKey) keys.push('Alt')
  if (press.shiftKey) keys.push('Shift')
  keys.push(keyName(press))
  return keys
}

const canonical = (chord: Chord): string => {
  const mods = chord.filter(key => MODIFIERS.has(key)).toSorted()
  const rest = chord
    .filter(key => !MODIFIERS.has(key))
    .map(key => (key.length === 1 ? key.toUpperCase() : key))
  return [...mods, ...rest].join('+')
}

/** Two chords press the same keys (modifier order and letter case do not matter). */
export const sameChord = (a: Chord, b: Chord): boolean => canonical(a) === canonical(b)

/** A chord with no `Mod` or `Alt` types a character or moves a caret where the user types. */
export const typesInFields = (chord: Chord): boolean => !chord.includes('Mod') && !chord.includes('Alt')

/** The chords that run `id`: the user's own, else main's defaults. */
export const chordsOf = (id: string, user: UserBindings): readonly Chord[] =>
  user[id] ?? KEY_ACTIONS.find(action => action.id === id)?.chords ?? []

/** Every bindable action a chord runs under these bindings, in table order. */
export const actionsPressedBy = (chord: Chord, user: UserBindings): readonly string[] =>
  KEY_ACTIONS.filter(
    action => action.fixed !== true && chordsOf(action.id, user).some(bound => sameChord(bound, chord)),
  ).map(action => action.id)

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
