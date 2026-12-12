/** Persist the layout per interface mode. A template remembers placement and visibility,
 * never an open chat, a file path or a terminal process. */
import { navigation } from './navigation'
import { isSplit, type Split } from './split'
import type { KeyValue } from '../core/kv'
import { createStore, derive, type ReadStore } from '../core/store'

export const MODE_KEY = 'hermes.desktop.interfaceMode.v1'
export const THEME_KEY = 'hermes-desktop-mode-v1'

export type Side = 'files' | 'review' | 'browser' | 'logs' | null

interface Arrangement {
  readonly flipped: boolean
  readonly tabs: boolean
  readonly chats: boolean
  readonly status: boolean
  readonly side: Side
  readonly chatWidth: number
  readonly fileWidth: number
  /** Percentage of the viewport. Older layouts use the default. */
  readonly terminalHeight?: number
  readonly splits?: Split
}
interface Template {
  readonly name: string
  readonly arrangement: Arrangement
}

export const MIN_WIDTH = 220
export const MAX_WIDTH = 800
export const bounded = (width: number) => Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(width)))
export const TERMINAL_HEIGHT = { min: 12, initial: 32, max: 75 } as const
export const terminalHeightPercent = (value: number) =>
  Math.max(TERMINAL_HEIGHT.min, Math.min(TERMINAL_HEIGHT.max, Math.round(value)))

const defaults = (): Arrangement => ({
  flipped: false,
  tabs: true,
  chats: true,
  status: true,
  side: null,
  chatWidth: 340,
  fileWidth: 320,
})

export const isArrangement = (data: unknown): data is Arrangement =>
  typeof data === 'object' &&
  data !== null &&
  'flipped' in data &&
  typeof data.flipped === 'boolean' &&
  'tabs' in data &&
  typeof data.tabs === 'boolean' &&
  'chats' in data &&
  typeof data.chats === 'boolean' &&
  'status' in data &&
  typeof data.status === 'boolean' &&
  'side' in data &&
  (data.side === null ||
    data.side === 'files' ||
    data.side === 'review' ||
    data.side === 'browser' ||
    data.side === 'logs') &&
  'chatWidth' in data &&
  typeof data.chatWidth === 'number' &&
  data.chatWidth === bounded(data.chatWidth) &&
  'fileWidth' in data &&
  typeof data.fileWidth === 'number' &&
  data.fileWidth === bounded(data.fileWidth) &&
  (!('terminalHeight' in data) ||
    (typeof data.terminalHeight === 'number' &&
      data.terminalHeight === terminalHeightPercent(data.terminalHeight))) &&
  (!('splits' in data) || isSplit(data.splits))

const template = (data: unknown): data is Template =>
  typeof data === 'object' &&
  data !== null &&
  'name' in data &&
  typeof data.name === 'string' &&
  'arrangement' in data &&
  isArrangement(data.arrangement)

const read = (kv: KeyValue, key: string): unknown => {
  try {
    return JSON.parse(kv.get(key) ?? 'null')
  } catch {
    return null
  }
}

export const createLayout = (kv: KeyValue, look: ReadStore<{ readonly simple?: boolean }>) => {
  let simple = !!look.get().simple
  const key = (shell = 'portal') => 'hermes.desktop.layout.' + shell + (simple ? '.simple.v1' : '.v1')
  // A pane summoned in Simple lasts for this session. Advanced retains all
  // its positions, split geometry, visibility and panel preferences.
  const resting = (value: Arrangement): Arrangement =>
    simple ? { ...value, status: false, side: null } : value
  const persistNow = () => kv.set(key(), JSON.stringify(resting(snapshot())))
  const stored = () => {
    const value = read(kv, key())
    if (isArrangement(value)) return resting(value)
    // Older homes can have only the retired layout. Keep it available for rollback.
    const previous = read(kv, key('classic'))
    return resting(isArrangement(previous) ? previous : defaults())
  }
  const initial = stored()
  const saved = read(kv, 'hermes.desktop.templates.v1')
  const templates = createStore<readonly Template[]>(Array.isArray(saved) ? saved.filter(template) : [])
  templates.subscribe(() => kv.set('hermes.desktop.templates.v1', JSON.stringify(templates.get())))
  const chats = createStore(initial.chats)
  const tabs = createStore(initial.tabs)
  const status = createStore(initial.status)
  const side = createStore(initial.side)
  const flipped = createStore(initial.flipped)
  const chatWidth = createStore(initial.chatWidth)
  const fileWidth = createStore(initial.fileWidth)
  const terminalHeight = createStore(initial.terminalHeight ?? TERMINAL_HEIGHT.initial)
  const splits = createStore(initial.splits ?? null)
  const editing = createStore(false)
  const snapshot = (): Arrangement => ({
    chats: chats.get(),
    status: status.get(),
    tabs: tabs.get(),
    side: side.get(),
    flipped: flipped.get(),
    chatWidth: chatWidth.get(),
    fileWidth: fileWidth.get(),
    terminalHeight: terminalHeight.get(),
    splits: splits.get(),
  })
  const apply = (next: Arrangement) => {
    chats.set(next.chats)
    status.set(next.status)
    tabs.set(next.tabs)
    side.set(next.side)
    flipped.set(next.flipped)
    chatWidth.set(next.chatWidth)
    fileWidth.set(next.fileWidth)
    terminalHeight.set(next.terminalHeight ?? TERMINAL_HEIGHT.initial)
    splits.set(next.splits ?? null)
  }
  // One write for a template or a whole synchronous group of changes.
  let pending = false
  const persist = () => {
    if (pending) return
    pending = true
    queueMicrotask(() => {
      pending = false
      persistNow()
    })
  }
  for (const entry of [chats, status, tabs, side, flipped, chatWidth, fileWidth, terminalHeight, splits])
    entry.subscribe(persist)
  look.subscribe(() => {
    if (simple === !!look.get().simple) return
    if (pending) persistNow()
    simple = !!look.get().simple
    editing.set(false)
    apply(stored())
  })
  return {
    simple: derive(look, value => !!value.simple),
    ...navigation(chats),
    // Settings and templates edit the saved arrangement even when navigation is a sheet.
    dockedChats: chats,
    status,
    tabs,
    side,
    flipped,
    chatWidth,
    fileWidth,
    terminalHeight,
    splits,
    editing,
    templates,
    snapshot,
    saved: () => pending || kv.get(key()) !== null || kv.get(key('classic')) !== null,
    apply,
    reset: () => apply(resting(defaults())),
    save: (name: string) =>
      templates.update(list => [
        ...list.filter(item => item.name !== name),
        { name, arrangement: snapshot() },
      ]),
    remove: (name: string) => templates.update(list => list.filter(item => item.name !== name)),
  }
}
