/**
 * T19 / T20 (notes/bugclasses/desktop-tui-state.md; formal/desktop_lifecycle): generated
 * interleavings of dials, live turns, quits, prompt answers, child exits and stubborn children,
 * driven through the real `Lifecycle` and `ChildRegistry` with a fake process spawner.
 *
 * After every step: once the phase has left `running` for `quitting` it never comes back; a spawn
 * is refused exactly when the app is quitting; when the app has exited every child it spawned is
 * dead and got exactly one SIGTERM (and a SIGKILL only if it ignored that).
 *
 * Counterexamples replayed on `main` (formal/desktop_lifecycle/README.md):
 * - QuitIsOneWay: an SSH backend is up, the user quits, a turn starts during the teardown, the
 *   re-entered quit asks, the user keeps running: `main` is back in running with a dead backend.
 * - QuitStopsEveryChild: a dial spawns `gateway ensure`, the user quits, the app exits while the
 *   ensure client runs on.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { ChildRegistry, SpawnRefused } from '../../main/children.ts'
import type { Process, Timers } from '../../main/children.ts'
import { Lifecycle, transition } from '../../main/lifecycle.ts'
import type { Phase } from '../../main/lifecycle.ts'
import type { Logger } from '../../main/log.ts'

const silent: Logger = { debug() {}, info() {}, warn() {}, error() {}, flush() {} }

test('a file draft opened during the quit prompt prevents teardown until resolved, even on relaunch', () => {
  let dirty = false
  const lifecycle = new Lifecycle({
    children: new ChildRegistry(() => {
      throw new Error('no spawns')
    }),
    log: silent,
    exit: () => {},
    ask: () => {},
    protectEdits: () => dirty,
  })
  lifecycle.reportWork(1, { count: 1, titles: ['live turn'] })
  lifecycle.requestQuit()
  expect(lifecycle.phase).toBe('asking')
  dirty = true
  lifecycle.requestQuit(true)
  expect(lifecycle.phase).toBe('asking')
  lifecycle.answer('quit')
  expect(lifecycle.phase).toBe('running')
  lifecycle.forgetWindow(1)
  lifecycle.requestQuit()
  expect(lifecycle.phase).toBe('running')
  dirty = false
  lifecycle.requestQuit()
  expect(lifecycle.phase).toBe('quitting')
})

class FakeProcess implements Process {
  readonly pid: number
  readonly signals: ('SIGTERM' | 'SIGKILL')[] = []
  ignoresTerm = false
  alive = true
  readonly exited: Promise<number | null>
  #resolve: (code: number | null) => void = () => {}

  constructor(pid: number) {
    this.pid = pid
    this.exited = new Promise(resolve => (this.#resolve = resolve))
  }
  kill(signal: 'SIGTERM' | 'SIGKILL'): void {
    this.signals.push(signal)
    if (signal === 'SIGKILL' || !this.ignoresTerm) this.exit(null)
  }
  exit(code: number | null): void {
    if (!this.alive) return
    this.alive = false
    this.#resolve(code)
  }
}

class ManualTimers implements Timers {
  #pending = new Map<number, () => void>()
  #next = 1
  setTimeout(fn: () => void, _ms: number): () => void {
    const id = this.#next++
    this.#pending.set(id, fn)
    return () => void this.#pending.delete(id)
  }
  fireAll(): void {
    const due = [...this.#pending.values()]
    this.#pending.clear()
    for (const fn of due) fn()
  }
}

interface World {
  lifecycle: Lifecycle
  children: ChildRegistry
  processes: FakeProcess[]
  timers: ManualTimers
  asked: number
  exits: number
  phases: Phase[]
}

function world(): World {
  const processes: FakeProcess[] = []
  const timers = new ManualTimers()
  const children = new ChildRegistry(
    () => {
      const process = new FakeProcess(processes.length + 100)
      processes.push(process)
      return process
    },
    { timers, graceMs: 10 },
  )
  const w: World = {
    lifecycle: undefined as never,
    children,
    processes,
    timers,
    asked: 0,
    exits: 0,
    phases: ['running'],
  }
  w.lifecycle = new Lifecycle({
    children,
    ask: () => void (w.asked += 1),
    exit: () => void (w.exits += 1),
    log: silent,
  })
  w.lifecycle.onPhase(phase => void w.phases.push(phase))
  // Closing windows takes until the next timer tick, so commands land during the teardown too.
  w.lifecycle.onTeardown('windows', () => new Promise<void>(resolve => void timers.setTimeout(resolve, 0)))
  return w
}

const registry = (w: World): ChildRegistry => w.children

const settle = async (): Promise<void> => {
  for (let i = 0; i < 50; i += 1) await Promise.resolve()
}

type Command = { check: (w: World) => boolean; run: (w: World) => Promise<void>; toString: () => string }
const command = (
  name: string,
  run: (w: World) => void | Promise<void>,
  check: (w: World) => boolean = () => true,
): Command => ({
  check,
  run: async w => {
    const before = w.lifecycle.phase
    await run(w)
    await settle()
    invariants(w, before)
  },
  toString: () => name,
})

function invariants(w: World, before: Phase): void {
  const after = w.lifecycle.phase
  // One-way: nothing leaves quitting except to quit, and nothing leaves quit.
  if (before === 'quitting') expect(['quitting', 'quit']).toContain(after)
  if (before === 'quit') expect(after).toBe('quit')
  const firstQuitting = w.phases.indexOf('quitting')
  if (firstQuitting >= 0)
    expect(w.phases.slice(firstQuitting).every(p => p === 'quitting' || p === 'quit')).toBe(true)
  // The registry is open exactly while the app is not quitting.
  expect(registry(w).open).toBe(after === 'running' || after === 'asking')
  if (after === 'quit') {
    expect(w.exits).toBe(1)
    for (const process of w.processes) {
      expect(process.alive).toBe(false)
      expect(process.signals.filter(s => s === 'SIGTERM').length).toBeLessThanOrEqual(1)
      expect(process.signals.filter(s => s === 'SIGKILL').length).toBeLessThanOrEqual(1)
      if (process.signals.includes('SIGKILL')) expect(process.ignoresTerm).toBe(true)
    }
    expect(registry(w).size).toBe(0)
  } else {
    expect(w.exits).toBe(0)
  }
}

const dial = (label: string) =>
  command(`dial(${label})`, w => {
    const phase = w.lifecycle.phase
    let refused = false
    try {
      registry(w).spawn(label, 'hermes', ['gateway', 'ensure', '--json'])
      // A slow teardown (an SSH backend) holds the app in `quitting` until the grace ends.
      if (label === 'ssh') (w.processes.at(-1) as FakeProcess).ignoresTerm = true
    } catch (error) {
      expect(error).toBeInstanceOf(SpawnRefused)
      refused = true
    }
    expect(refused).toBe(phase === 'quitting' || phase === 'quit')
  })

const commands = [
  fc.constantFrom('ensure', 'ssh').map(dial),
  fc
    .tuple(fc.integer({ min: 1, max: 3 }), fc.integer({ min: 0, max: 2 }))
    .map(([window, count]) =>
      command(`work(${window}, ${count})`, w =>
        w.lifecycle.reportWork(window, { count, titles: count ? ['t'] : [] }),
      ),
    ),
  fc
    .integer({ min: 1, max: 3 })
    .map(window => command(`closeWindow(${window})`, w => w.lifecycle.forgetWindow(window))),
  fc.boolean().map(force => command(`quit(${force ? 'force' : ''})`, w => w.lifecycle.requestQuit(force))),
  fc.constantFrom('keep' as const, 'quit' as const).map(choice =>
    command(
      `answer(${choice})`,
      w => w.lifecycle.answer(choice),
      w => w.lifecycle.phase === 'asking',
    ),
  ),
  fc.nat(5).map(index =>
    command(
      `childExits(${index})`,
      w => w.processes[index]?.exit(0),
      w => index < w.processes.length,
    ),
  ),
  fc.nat(5).map(index =>
    command(
      `childIgnoresSigterm(${index})`,
      w => {
        const process = w.processes[index]
        if (process !== undefined) process.ignoresTerm = true
      },
      w => index < w.processes.length,
    ),
  ),
  fc.constant(command('graceElapses', w => w.timers.fireAll())),
]

describe('lifecycle', () => {
  test('generated interleavings keep the quit one-way, refuse late spawns and leave no child', async () => {
    await fc.assert(
      fc.asyncProperty(fc.array(fc.oneof(...commands), { maxLength: 25 }), async cmds => {
        const w = world()
        for (const cmd of cmds) if (cmd.check(w)) await cmd.run(w)
        // Whatever happened, a forced quit and the grace period always end in an exited app.
        await command('quit(force)', x => x.lifecycle.requestQuit(true)).run(w)
        await command('graceElapses', x => x.timers.fireAll()).run(w)
        await command('graceElapses', x => x.timers.fireAll()).run(w)
        expect(w.lifecycle.phase).toBe('quit')
      }),
      { numRuns: 1000 },
    )
  }, 60_000)

  test('main counterexample QuitIsOneWay: a turn during the teardown cannot reopen the app', async () => {
    const w = world()
    for (const step of [
      dial('ssh'),
      command('quit', x => x.lifecycle.requestQuit()),
      command('work', x => x.lifecycle.reportWork(7, { count: 1, titles: ['Fix the flaky test'] })),
      command('quit again', x => x.lifecycle.requestQuit()),
      command('keep running?', x => x.lifecycle.answer('keep')),
    ]) {
      await step.run(w)
      expect(w.lifecycle.phase).toBe(
        w.processes.length > 0 && step.toString() !== 'dial(ssh)' ? 'quitting' : 'running',
      )
    }
    await command('graceElapses', x => x.timers.fireAll()).run(w)
    await command('graceElapses', x => x.timers.fireAll()).run(w)
    expect(w.asked).toBe(0)
    expect(w.lifecycle.phase).toBe('quit')
  })

  test('main counterexample QuitStopsEveryChild: the ensure client is stopped before the app exits', async () => {
    const w = world()
    await dial('ensure').run(w)
    await command('quit', x => x.lifecycle.requestQuit()).run(w)
    await command('windowsClosed', x => x.timers.fireAll()).run(w)
    expect(w.processes[0]?.alive).toBe(false)
    expect(w.exits).toBe(1)
  })

  test('the transition table never maps quitting or quit back to running or asking', () => {
    const events = [
      { type: 'quit', force: false },
      { type: 'quit', force: true },
      { type: 'answer', choice: 'keep' },
      { type: 'answer', choice: 'quit' },
      { type: 'settled' },
    ] as const
    for (const phase of ['quitting', 'quit'] as const) {
      for (const event of events) {
        for (const busy of [false, true]) {
          expect(['quitting', 'quit']).toContain(transition(phase, event, busy).phase)
        }
      }
    }
  })
})
