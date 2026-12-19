/**
 * The chat windows' background throttling as a runtime dial (`main/stream-throttle.ts`), driven by
 * random sequences of turns, window visibility, fullscreen, speech and closes, against what `main`'s
 * fix history asks:
 * - 8ccb4c2cee: once every turn has settled and the trailing delay has passed, every window may be
 *   throttled again (an idle, minimized Hermes burned ~20% CPU with a static opt-out);
 * - while a turn runs every visible, unminimized window paints; a hidden one does not, unless
 *   speech is reading its reply (1c75623ca1);
 * - the final flush lands: a visible window keeps painting until the trailing delay has passed;
 * - 3632f9173d / aa58f39576: on native Wayland a fullscreen window keeps the fleet painting while
 *   idle; anywhere else fullscreen changes nothing.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { StreamThrottle } from '../../main/stream-throttle.ts'
import type { ThrottledWindow } from '../../main/stream-throttle.ts'

type Event = Parameters<ThrottledWindow['on']>[0]

class FakeWindow implements ThrottledWindow {
  visible = true
  minimized = false
  fullScreen = false
  destroyed = false
  /** The page's background throttling: on for a new window (Electron's default), then the last value set. */
  throttling = true
  readonly #listeners = new Map<Event, (() => void)[]>()
  readonly webContents = {
    isDestroyed: () => this.destroyed,
    getBackgroundThrottling: () => this.throttling,
    setBackgroundThrottling: (allowed: boolean) => {
      this.throttling = allowed
    },
  }
  isDestroyed = () => this.destroyed
  isVisible = () => this.visible
  isMinimized = () => this.minimized
  isFullScreen = () => this.fullScreen
  on(event: Event, listener: () => void): void {
    this.#listeners.set(event, [...(this.#listeners.get(event) ?? []), listener])
  }
  emit(event: Event): void {
    for (const listener of this.#listeners.get(event) ?? []) listener()
  }
}

class FakeTimers {
  pending: { fn: () => void; live: boolean }[] = []
  setTimeout = (fn: () => void) => {
    const entry = { fn, live: true }
    this.pending.push(entry)
    return () => {
      entry.live = false
    }
  }
  fireAll(): void {
    const due = this.pending.filter(entry => entry.live)
    this.pending = []
    for (const entry of due) {
      entry.live = false
      entry.fn()
    }
  }
}

type Command =
  | { kind: 'busy'; busy: boolean }
  | { kind: 'fire' }
  | {
      kind: 'window'
      index: number
      action: 'show' | 'hide' | 'minimize' | 'restore' | 'enter' | 'leave' | 'close'
    }
  | { kind: 'voice'; index: number; active: boolean }
  | { kind: 'open' }

const command: fc.Arbitrary<Command> = fc.oneof(
  fc.record({ kind: fc.constant('busy' as const), busy: fc.boolean() }),
  fc.record({ kind: fc.constant('fire' as const) }),
  fc.record({
    kind: fc.constant('window' as const),
    index: fc.nat(3),
    action: fc.constantFrom('show', 'hide', 'minimize', 'restore', 'enter', 'leave', 'close' as const),
  }),
  fc.record({ kind: fc.constant('voice' as const), index: fc.nat(3), active: fc.boolean() }),
  fc.record({ kind: fc.constant('open' as const) }),
)

interface World {
  readonly throttle: StreamThrottle
  readonly timers: FakeTimers
  readonly windows: FakeWindow[]
  readonly voice: Set<FakeWindow>
  busy: boolean
}

function world(wayland: boolean): World {
  const timers = new FakeTimers()
  const throttle = new StreamThrottle({ keepFullscreenPainting: wayland, timers, delayMs: 5000 })
  const windows = [new FakeWindow(), new FakeWindow()]
  for (const window of windows) throttle.register(window)
  return { throttle, timers, windows, voice: new Set(), busy: false }
}

function step(w: World, c: Command): void {
  const live = w.windows.filter(window => !window.destroyed)
  if (c.kind === 'busy') {
    w.busy = c.busy
    w.throttle.update(c.busy)
  } else if (c.kind === 'fire') w.timers.fireAll()
  else if (c.kind === 'open') {
    const window = new FakeWindow()
    w.windows.push(window)
    w.throttle.register(window)
  } else if (c.kind === 'voice') {
    const window = live[c.index % Math.max(1, live.length)]
    if (window === undefined) return
    if (c.active) w.voice.add(window)
    else w.voice.delete(window)
    w.throttle.setVoiceActive(window, c.active)
  } else {
    const window = live[c.index % Math.max(1, live.length)]
    if (window === undefined) return
    if (c.action === 'show') window.visible = true
    else if (c.action === 'hide') window.visible = false
    else if (c.action === 'minimize') window.minimized = true
    else if (c.action === 'restore') window.minimized = false
    else if (c.action === 'enter') window.fullScreen = true
    else if (c.action === 'leave') window.fullScreen = false
    else {
      window.destroyed = true
      w.voice.delete(window)
      window.emit('closed')
      return
    }
    const event: Event =
      c.action === 'enter' ? 'enter-full-screen' : c.action === 'leave' ? 'leave-full-screen' : c.action
    window.emit(event)
  }
}

const paints = (w: World, window: FakeWindow): boolean =>
  (window.visible && !window.minimized) || w.voice.has(window)

test('while a turn runs, visible windows and speaking ones paint; hidden ones may be throttled', () => {
  fc.assert(
    fc.property(fc.boolean(), fc.array(command, { maxLength: 40 }), (wayland, commands) => {
      const w = world(wayland)
      for (const c of commands) {
        step(w, c)
        if (!w.busy) continue
        for (const window of w.windows.filter(x => !x.destroyed))
          expect(window.throttling).toBe(!paints(w, window))
      }
    }),
  )
})

test('settled and past the trailing delay, every window may be throttled again (8ccb4c2cee)', () => {
  fc.assert(
    fc.property(fc.boolean(), fc.array(command, { maxLength: 40 }), (wayland, commands) => {
      const w = world(wayland)
      for (const c of commands) step(w, c)
      step(w, { kind: 'busy', busy: false })
      // Native Wayland keeps the fleet painting while a window is fullscreen (3632f9173d).
      for (const window of w.windows.filter(x => !x.destroyed && x.fullScreen)) {
        window.fullScreen = false
        window.emit('leave-full-screen')
      }
      w.timers.fireAll()
      for (const window of w.windows.filter(x => !x.destroyed)) expect(window.throttling).toBe(true)
      expect(w.throttle.unthrottled).toBe(false)
    }),
  )
})

test('the final flush lands: a visible window paints until the trailing delay has passed', () => {
  fc.assert(
    fc.property(fc.boolean(), fc.array(command, { maxLength: 30 }), (wayland, commands) => {
      const w = world(wayland)
      for (const c of commands) step(w, c)
      step(w, { kind: 'busy', busy: true })
      step(w, { kind: 'busy', busy: false })
      for (const window of w.windows.filter(x => !x.destroyed))
        expect(window.throttling).toBe(!paints(w, window))
      // A new turn inside the delay cancels the re-throttle.
      step(w, { kind: 'busy', busy: true })
      w.timers.fireAll()
      expect(w.throttle.unthrottled).toBe(true)
    }),
  )
})

test('fullscreen keeps the fleet painting while idle on native Wayland only (3632f9173d, aa58f39576)', () => {
  for (const wayland of [true, false]) {
    const w = world(wayland)
    const [first, second] = w.windows
    if (first === undefined || second === undefined) throw new Error('two windows')
    step(w, { kind: 'window', index: 0, action: 'enter' })
    w.timers.fireAll()
    expect(first.throttling).toBe(!wayland)
    expect(second.throttling).toBe(!wayland)
    // Leaving fullscreen while idle re-arms the trailing throttle.
    step(w, { kind: 'window', index: 0, action: 'leave' })
    expect(first.throttling).toBe(!wayland)
    w.timers.fireAll()
    expect(first.throttling).toBe(true)
    expect(second.throttling).toBe(true)
  }
})

test('a new window takes the current state at once, and a closed one drops out', () => {
  const w = world(false)
  step(w, { kind: 'busy', busy: true })
  step(w, { kind: 'open' })
  expect(w.windows.at(-1)?.throttling).toBe(false)
  step(w, { kind: 'window', index: 2, action: 'close' })
  step(w, { kind: 'busy', busy: false })
  w.timers.fireAll()
  expect(w.windows.at(-1)?.throttling).toBe(false)
  expect(w.windows.slice(0, 2).map(x => x.throttling)).toEqual([true, true])
})
