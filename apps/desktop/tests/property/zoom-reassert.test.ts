/**
 * A window kept at the persisted UI scale (`main/zoom-reassert.ts`), driven by random sequences of
 * window events, in-page navigations and Chromium dropping the zoom, against what `main`'s fix
 * history asks:
 * - #48658 / #38854 / #79863: a main-frame in-page navigation (a hash route) puts the level back;
 *   a subframe's does not touch it;
 * - 036b659527 / #50837: show, restore, focus (and on Windows maximize/unmaximize) put it back;
 * - fab0de1c5b: on Linux, resize/move/focus wait 100 ms for quiet, then up to three more checks
 *   300 ms apart catch a level the compositor dropped after the re-apply;
 * - #84818: a window that already shows the level is never re-applied (no churn in a resize storm).
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import {
  keepZoom,
  MAX_SETTLE_CHECKS,
  reassertEvents,
  RESIZE_DELAY_MS,
  SETTLE_DELAY_MS,
  type ZoomedWindow,
  type ZoomWindowEvent,
} from '../../main/zoom-reassert.ts'

class FakeContents {
  level = 0
  destroyed = false
  sets = 0
  #navigate: ((event: unknown, url: string, isMainFrame: boolean) => void)[] = []
  isDestroyed = () => this.destroyed
  getZoomLevel = () => this.level
  setZoomLevel = (level: number) => {
    this.level = level
    this.sets++
  }
  on(_event: 'did-navigate-in-page', listener: (event: unknown, url: string, isMainFrame: boolean) => void) {
    this.#navigate.push(listener)
  }
  navigate(isMainFrame: boolean): void {
    for (const listener of this.#navigate) listener({}, 'app://index.html#/x', isMainFrame)
  }
}

class FakeWindow implements ZoomedWindow {
  destroyed = false
  readonly webContents = new FakeContents()
  readonly #listeners = new Map<string, (() => void)[]>()
  isDestroyed = () => this.destroyed
  on(event: ZoomWindowEvent | 'closed', listener: () => void): void {
    this.#listeners.set(event, [...(this.#listeners.get(event) ?? []), listener])
  }
  emit(event: string): void {
    for (const listener of this.#listeners.get(event) ?? []) listener()
  }
}

/** A clock that only moves when told to. */
class FakeTimers {
  now = 0
  #queue: { at: number; run: () => void; live: boolean }[] = []
  setTimeout = (run: () => void, ms: number) => {
    const entry = { at: this.now + ms, run, live: true }
    this.#queue.push(entry)
    return () => {
      entry.live = false
    }
  }
  advance(ms: number): void {
    const until = this.now + ms
    for (;;) {
      const next = this.#queue.filter(e => e.live && e.at <= until).toSorted((a, b) => a.at - b.at)[0]
      if (next === undefined) break
      this.now = next.at
      next.live = false
      next.run()
    }
    this.now = until
  }
  get live(): number {
    return this.#queue.filter(e => e.live).length
  }
}

const LEVEL = 1.5
const setup = (platform: NodeJS.Platform) => {
  const window = new FakeWindow()
  const timers = new FakeTimers()
  window.webContents.level = LEVEL
  keepZoom(window, () => LEVEL, platform, timers)
  return { window, contents: window.webContents, timers }
}

test('a main-frame in-page navigation that dropped the zoom puts it back; a subframe one does not', () => {
  const { contents } = setup('linux')
  contents.level = 0
  contents.navigate(false)
  expect(contents.level).toBe(0)
  contents.navigate(true)
  expect(contents.level).toBe(LEVEL)
  contents.navigate(true)
  expect(contents.sets).toBe(1)
})

test('show, restore and focus put it back at once on macOS and Windows; maximize only on Windows', () => {
  for (const platform of ['darwin', 'win32'] as const) {
    for (const event of ['show', 'restore', 'focus', 'maximize', 'unmaximize'] as const) {
      const { window, contents } = setup(platform)
      contents.level = 0
      window.emit(event)
      const listened = platform === 'win32' || (event !== 'maximize' && event !== 'unmaximize')
      expect([platform, event, contents.level]).toEqual([platform, event, listened ? LEVEL : 0])
    }
  }
  expect(reassertEvents('darwin')).toContain('resized')
  expect(reassertEvents('linux')).not.toContain('resized')
})

test('on Linux a resize storm re-applies once, 100 ms after the last event, then settle checks catch a late drop', () => {
  const { window, contents, timers } = setup('linux')
  contents.level = 0
  for (let i = 0; i < 20; i++) {
    window.emit('resize')
    timers.advance(RESIZE_DELAY_MS - 1)
  }
  expect(contents.level).toBe(0)
  timers.advance(1)
  expect(contents.level).toBe(LEVEL)
  // The compositor drops it again after the re-apply: a settle check restores it.
  contents.level = 0
  timers.advance(SETTLE_DELAY_MS)
  expect(contents.level).toBe(LEVEL)
  timers.advance(SETTLE_DELAY_MS * (MAX_SETTLE_CHECKS + 2))
  expect(timers.live).toBe(0)
})

const linuxEvent = fc.constantFrom<ZoomWindowEvent>('show', 'restore', 'focus', 'resize', 'move')
const step = fc.oneof(
  fc.record({ kind: fc.constant('event' as const), event: linuxEvent }),
  fc.record({ kind: fc.constant('drop' as const), to: fc.constantFrom(0, -1, 2) }),
  fc.record({ kind: fc.constant('navigate' as const), mainFrame: fc.boolean() }),
  fc.record({ kind: fc.constant('wait' as const), ms: fc.integer({ min: 0, max: 1500 }) }),
)

test('on Linux, any sequence: a drop followed by an event ends at the level once the clock runs out; no idle re-apply', () => {
  fc.assert(
    fc.property(fc.array(step, { maxLength: 40 }), linuxEvent, (steps, last) => {
      const { window, contents, timers } = setup('linux')
      for (const s of steps) {
        if (s.kind === 'event') window.emit(s.event)
        else if (s.kind === 'drop') contents.level = s.to
        else if (s.kind === 'navigate') contents.navigate(s.mainFrame)
        else timers.advance(s.ms)
      }
      contents.level = 0
      window.emit(last)
      timers.advance(RESIZE_DELAY_MS + SETTLE_DELAY_MS * (MAX_SETTLE_CHECKS + 1))
      expect(contents.level).toBe(LEVEL)
      expect(timers.live).toBe(0)
      // At the level, nothing more re-applies (#84818).
      const sets = contents.sets
      window.emit('resize')
      window.emit('focus')
      contents.navigate(true)
      timers.advance(RESIZE_DELAY_MS + SETTLE_DELAY_MS * (MAX_SETTLE_CHECKS + 1))
      expect(contents.sets).toBe(sets)
    }),
    { numRuns: 300 },
  )
})

test('on Linux a focus (also an in-app focus shift) waits for quiet instead of jumping mid-interaction', () => {
  const { window, contents, timers } = setup('linux')
  contents.level = 0
  window.emit('focus')
  expect(contents.level).toBe(0)
  timers.advance(RESIZE_DELAY_MS)
  expect(contents.level).toBe(LEVEL)
})

test('a closed window leaves no timer; a destroyed one is never touched', () => {
  const { window, contents, timers } = setup('linux')
  contents.level = 0
  window.emit('resize')
  window.emit('show')
  window.emit('closed')
  expect(timers.live).toBe(0)
  contents.destroyed = true
  contents.level = 0
  window.emit('show')
  contents.navigate(true)
  expect(contents.level).toBe(0)
})
