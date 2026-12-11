/**
 * The terminal pane's store (`panes/terminals.ts`) against any order of the user's acts and the
 * main process's answers.
 *
 * A tab's life (`step`): exited and failed are final, a shell is running only after it started,
 * and a started event names the shell the tab then shows. A table that lets a late start revive
 * an exited tab is shown failing the same property.
 *
 * The store, driven through a bridge that answers starts whenever the test says and screens that
 * type and resize whenever the test says: every shell main started is ended exactly once, by a
 * dispose or by its own exit and never both, and never while its tab is open (a tab closed while
 * its shell was starting disposes the shell when the start answers); input and resizes reach only
 * a running shell; a screen is disposed exactly when its tab goes; the active tab is one of the
 * tabs, null exactly when there are none, and the pane hides each time the last tab goes.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { TerminalExit, TerminalStart } from '@hermes/desktop-ipc'

import {
  createTerminals,
  step,
  type Life,
  type LifeEvent,
  type Screen,
  type Size,
  type TerminalPort,
} from '../../panes/terminals'
import { holds } from './support/holds'

const lifeEvent: fc.Arbitrary<LifeEvent> = fc.oneof(
  fc.record({
    kind: fc.constant('started' as const),
    pty: fc.constantFrom('a', 'b'),
    shell: fc.constantFrom('bash', 'zsh'),
  }),
  fc.record({ kind: fc.constant('failed' as const), reason: fc.constantFrom('no shell', 'gone') }),
  fc.record({ kind: fc.constant('exited' as const), code: fc.option(fc.integer({ min: 0, max: 2 })) }),
)

type Step = typeof step

/** The first broken rule of a table over a run of events, or null. */
const replayLife = (table: Step, events: readonly LifeEvent[]): string | null => {
  let life: Life = { kind: 'starting' }
  for (const event of events) {
    const next = table(life, event)
    if ((life.kind === 'exited' || life.kind === 'failed') && next !== life)
      return `${life.kind} moved to ${next.kind}`
    if (
      next.kind === 'running' &&
      life.kind !== 'running' &&
      (life.kind !== 'starting' || event.kind !== 'started')
    )
      return `running from ${life.kind} on ${event.kind}`
    if (next.kind === 'exited' && life.kind !== 'exited' && life.kind !== 'running')
      return `exited from ${life.kind}`
    life = next
  }
  return null
}

const revivesOnLateStart: Step = (life, event) =>
  event.kind === 'started' ? { kind: 'running', pty: event.pty, shell: event.shell } : step(life, event)

describe("a terminal tab's life", () => {
  test('exited and failed are final; running only from a start', () => {
    holds(
      fc.property(fc.array(lifeEvent, { maxLength: 12 }), events => {
        expect(replayLife(step, events)).toBeNull()
      }),
      1000,
    )
  })

  test('a table that lets a late start revive an exited tab breaks the rule', () => {
    expect(() =>
      holds(
        fc.property(fc.array(lifeEvent, { maxLength: 12 }), events => {
          expect(replayLife(revivesOnLateStart, events)).toBeNull()
        }),
        1000,
      ),
    ).toThrow()
  })
})

type Act =
  | { readonly kind: 'create' }
  | { readonly kind: 'answer'; readonly pick: number; readonly ok: boolean }
  | { readonly kind: 'close'; readonly pick: number }
  | { readonly kind: 'closeOthers'; readonly pick: number }
  | { readonly kind: 'closeAll' }
  | { readonly kind: 'exit'; readonly pick: number }
  | { readonly kind: 'type'; readonly pick: number }
  | { readonly kind: 'resize'; readonly pick: number; readonly cols: number }
  | { readonly kind: 'select'; readonly pick: number }

const act: fc.Arbitrary<Act> = fc.oneof(
  { weight: 3, arbitrary: fc.constant({ kind: 'create' as const }) },
  {
    weight: 3,
    arbitrary: fc.record({ kind: fc.constant('answer' as const), pick: fc.nat(), ok: fc.boolean() }),
  },
  { weight: 2, arbitrary: fc.record({ kind: fc.constant('close' as const), pick: fc.nat() }) },
  { weight: 1, arbitrary: fc.record({ kind: fc.constant('closeOthers' as const), pick: fc.nat() }) },
  { weight: 1, arbitrary: fc.constant({ kind: 'closeAll' as const }) },
  { weight: 2, arbitrary: fc.record({ kind: fc.constant('exit' as const), pick: fc.nat() }) },
  { weight: 2, arbitrary: fc.record({ kind: fc.constant('type' as const), pick: fc.nat() }) },
  {
    weight: 2,
    arbitrary: fc.record({
      kind: fc.constant('resize' as const),
      pick: fc.nat(),
      cols: fc.integer({ min: 2, max: 200 }),
    }),
  },
  { weight: 1, arbitrary: fc.record({ kind: fc.constant('select' as const), pick: fc.nat() }) },
)

class FakeScreen implements Screen {
  disposed = 0
  current: Size = { cols: 80, rows: 24 }
  readonly #input: ((data: string) => void)[] = []
  readonly #resize: ((size: Size) => void)[] = []
  write(): void {}
  size(): Size {
    return this.current
  }
  onInput(listener: (data: string) => void): void {
    this.#input.push(listener)
  }
  onResize(listener: (size: Size) => void): void {
    this.#resize.push(listener)
  }
  dispose(): void {
    this.disposed += 1
  }
  type(data: string): void {
    for (const listener of this.#input) listener(data)
  }
  resize(size: Size): void {
    this.current = size
    for (const listener of this.#resize) listener(size)
  }
}

interface Pty {
  readonly id: string
  disposed: number
  exited: boolean
}

/** Lets every promise the store is waiting on settle (no timers: microtasks only). */
const settle = async (): Promise<void> => {
  for (let i = 0; i < 20; i += 1) await Promise.resolve()
}

/** Drives the store through `acts`; returns the first broken rule, or null. */
const replay = async (acts: readonly Act[]): Promise<string | null> => {
  const pending: ((answer: TerminalStart) => void)[] = []
  const ptys = new Map<string, Pty>()
  const problems: string[] = []
  const exitListeners: ((exit: TerminalExit) => void)[] = []
  let next = 0
  const usable = (id: string, what: string): void => {
    const pty = ptys.get(id)
    if (pty === undefined || pty.disposed > 0 || pty.exited)
      problems.push(`${what} sent to ${id}, which is not running`)
  }
  const dispose = (id: string): void => {
    const pty = ptys.get(id)
    if (pty === undefined) problems.push(`disposed ${id}, which main never started`)
    else if (pty.exited) problems.push(`disposed ${id} after it exited`)
    else pty.disposed += 1
  }
  const port: TerminalPort = {
    start: () => new Promise<TerminalStart>(resolve => pending.push(resolve)),
    attach: id => usable(id, 'attach'),
    write: id => usable(id, 'input'),
    resize: id => usable(id, 'a resize'),
    dispose,
    onOutput: () => undefined,
    onExit: listener => void exitListeners.push(listener),
  }
  const screens: FakeScreen[] = []
  let emptied = 0
  const terminals = createTerminals<FakeScreen>({
    port,
    makeScreen: () =>
      Promise.resolve(() => {
        const screen = new FakeScreen()
        screens.push(screen)
        return screen
      }),
    cwd: () => null,
    emptied: () => {
      emptied += 1
    },
  })
  const tabs = () => terminals.state.get().tabs
  const pickTab = (pick: number) => tabs()[pick % Math.max(1, tabs().length)]
  const liveScreen = (pick: number): FakeScreen | undefined => {
    const live = screens.filter(screen => screen.disposed === 0)
    return live[pick % Math.max(1, live.length)]
  }
  let expectedEmptied = 0
  for (const a of acts) {
    const before = tabs().length
    switch (a.kind) {
      case 'create':
        void terminals.create()
        break
      case 'answer': {
        if (pending.length === 0) break
        const [resolve] = pending.splice(a.pick % pending.length, 1)
        if (resolve === undefined) break
        if (a.ok) {
          const id = `pty-${next++}`
          ptys.set(id, { id, disposed: 0, exited: false })
          resolve({ ok: true, id, shell: 'bash', cwd: '/home' })
        } else resolve({ ok: false, reason: 'no shell' })
        break
      }
      case 'close': {
        const tab = pickTab(a.pick)
        if (tab !== undefined) terminals.close(tab.id)
        break
      }
      case 'closeOthers': {
        const tab = pickTab(a.pick)
        if (tab !== undefined) terminals.closeOthers(tab.id)
        break
      }
      case 'closeAll':
        terminals.closeAll()
        break
      case 'exit': {
        // Main reports an exit only for a shell it still holds.
        const live = [...ptys.values()].filter(pty => pty.disposed === 0 && !pty.exited)
        const pty = live[a.pick % Math.max(1, live.length)]
        if (pty === undefined) break
        pty.exited = true
        for (const listener of exitListeners) listener({ id: pty.id, code: 0, signal: null })
        break
      }
      case 'type':
        liveScreen(a.pick)?.type('x')
        break
      case 'resize':
        liveScreen(a.pick)?.resize({ cols: a.cols, rows: 24 })
        break
      case 'select': {
        const tab = pickTab(a.pick)
        if (tab !== undefined) terminals.select(tab.id)
        break
      }
      default: {
        const _exhaustive: never = a
        return _exhaustive
      }
    }
    // oxlint-disable-next-line no-await-in-loop -- each act settles before the next
    await settle()
    if (problems.length > 0) return problems.join('; ')
    const { active } = terminals.state.get()
    if (before > 0 && tabs().length === 0) expectedEmptied += 1
    if (emptied !== expectedEmptied)
      return `the pane hid ${emptied} times, the tabs emptied ${expectedEmptied} times`
    if ((active === null) !== (tabs().length === 0)) return `active ${active} with ${tabs().length} tabs`
    if (active !== null && !tabs().some(tab => tab.id === active)) return `active ${active} is not a tab`
    const open = new Set(tabs().flatMap(tab => (tab.life.kind === 'running' ? [tab.life.pty] : [])))
    for (const pty of ptys.values()) {
      if (pty.disposed > 1) return `${pty.id} disposed ${pty.disposed} times`
      if (open.has(pty.id) && (pty.disposed > 0 || pty.exited)) return `${pty.id} ended while its tab is open`
    }
    const openScreens = new Set(tabs().map(tab => terminals.screen(tab.id)))
    for (const screen of screens) {
      const isOpen = openScreens.has(screen)
      if (screen.disposed > 1) return 'a screen disposed twice'
      if (isOpen === (screen.disposed === 1))
        return isOpen ? 'an open tab lost its screen' : 'a closed tab kept its screen'
    }
  }
  // Every start answers and every tab closes: then every shell main started has ended once.
  while (pending.length > 0) {
    const id = `pty-${next++}`
    ptys.set(id, { id, disposed: 0, exited: false })
    pending.shift()?.({ ok: true, id, shell: 'bash', cwd: '/home' })
    // oxlint-disable-next-line no-await-in-loop -- one answer at a time
    await settle()
  }
  terminals.closeAll()
  await settle()
  if (problems.length > 0) return problems.join('; ')
  for (const pty of ptys.values())
    if (pty.disposed + (pty.exited ? 1 : 0) !== 1)
      return `${pty.id} ended ${pty.disposed} times, exited ${pty.exited}`
  return null
}

describe('the terminals store', () => {
  test('every started shell ends exactly once, and only running shells get input', async () => {
    await holds(
      fc.asyncProperty(fc.array(act, { maxLength: 40 }), async acts => {
        expect(await replay(acts)).toBeNull()
      }),
      400,
    )
  })
})
