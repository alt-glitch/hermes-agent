/** Persist the layout per shell. A template remembers placement and visibility,
 * never an open chat, a file path or a terminal process. */
import { isSplit, type Split } from './split'
import type { KeyValue } from '../core/kv'
import { createStore, type ReadStore } from '../core/store'

type Shell = 'classic' | 'portal'
type Side = 'files' | 'review' | 'browser' | null

interface Arrangement {
  readonly flipped: boolean
  readonly tabs: boolean
  readonly chats: boolean
  readonly status: boolean
  readonly side: Side
  readonly chatWidth: number
  readonly fileWidth: number
  readonly splits?: Split
}
interface Template {
  readonly name: string
  readonly arrangement: Arrangement
}

export const MIN_WIDTH = 220
export const MAX_WIDTH = 800
export const bounded = (width: number) => Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(width)))

const defaults = (shell: Shell): Arrangement => ({
  flipped: false,
  tabs: true,
  chats: true,
  status: true,
  side: null,
  chatWidth: shell === 'portal' ? 340 : 260,
  fileWidth: 320,
})

const valid = (data: unknown): data is Arrangement =>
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
  (data.side === null || data.side === 'files' || data.side === 'review' || data.side === 'browser') &&
  'chatWidth' in data &&
  typeof data.chatWidth === 'number' &&
  data.chatWidth === bounded(data.chatWidth) &&
  'fileWidth' in data &&
  typeof data.fileWidth === 'number' &&
  data.fileWidth === bounded(data.fileWidth) &&
  (!('splits' in data) || isSplit(data.splits))

const template = (data: unknown): data is Template =>
  typeof data === 'object' &&
  data !== null &&
  'name' in data &&
  typeof data.name === 'string' &&
  'arrangement' in data &&
  valid(data.arrangement)

const read = (kv: KeyValue, key: string): unknown => {
  try {
    return JSON.parse(kv.get(key) ?? 'null')
  } catch {
    return null
  }
}

export const createLayout = (kv: KeyValue, look: ReadStore<{ readonly shell: Shell }>) => {
  let shell = look.get().shell
  const key = () => 'hermes.desktop.layout.' + shell + '.v1'
  const stored = () => {
    const value = read(kv, key())
    return valid(value) ? value : defaults(shell)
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
    splits.set(next.splits ?? null)
  }
  // One write for a template or a whole synchronous group of changes.
  let pending = false
  const persist = () => {
    if (pending) return
    pending = true
    queueMicrotask(() => {
      pending = false
      kv.set(key(), JSON.stringify(snapshot()))
    })
  }
  for (const entry of [chats, status, tabs, side, flipped, chatWidth, fileWidth, splits])
    entry.subscribe(persist)
  look.subscribe(() => {
    if (shell === look.get().shell) return
    if (pending) kv.set(key(), JSON.stringify(snapshot()))
    shell = look.get().shell
    editing.set(false)
    apply(stored())
  })
  return {
    chats,
    status,
    tabs,
    side,
    flipped,
    chatWidth,
    fileWidth,
    splits,
    editing,
    templates,
    apply,
    reset: () => apply(defaults(shell)),
    save: (name: string) =>
      templates.update(list => [
        ...list.filter(item => item.name !== name),
        { name, arrangement: snapshot() },
      ]),
    remove: (name: string) => templates.update(list => list.filter(item => item.name !== name)),
  }
}
