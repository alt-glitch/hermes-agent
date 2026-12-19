/**
 * The window-control buttons (`main/windows/control.ts`) against `main`'s own performWindowControl
 * and windowControlState (electron/window-controls.ts), over generated presses on a recording
 * window: the same calls on the window in the same order (maximize toggles and then takes the
 * keyboard focus back, main 8ffc2f0369 for WSLg), and the same maximized state drawn afterwards.
 * main's `toggle-maximize` is `toggleMaximize` here; full screen and DevTools are not buttons in
 * main and are left out. Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { join } from 'node:path'
import type { Controllable, WindowAction } from '../../main/windows/control.ts'
import { controlWindow, windowState } from '../../main/windows/control.ts'

const MAIN = process.env['HERMES_MAIN']

/** A window that records what was done to it. */
class Recorder implements Controllable {
  readonly calls: string[] = []
  maximized = false
  fullscreen = false
  minimize(): void {
    this.calls.push('minimize')
  }
  maximize(): void {
    this.calls.push('maximize')
    this.maximized = true
  }
  unmaximize(): void {
    this.calls.push('unmaximize')
    this.maximized = false
  }
  isMaximized(): boolean {
    return this.maximized
  }
  setFullScreen(on: boolean): void {
    this.calls.push(`fullscreen:${on}`)
    this.fullscreen = on
  }
  isFullScreen(): boolean {
    return this.fullscreen
  }
  isFocused(): boolean {
    return true
  }
  focus(): void {
    this.calls.push('focus')
  }
  close(): void {
    this.calls.push('close')
  }
  isDestroyed(): boolean {
    return false
  }
}

const presses = fc.array(fc.constantFrom('minimize', 'toggle-maximize', 'close'), { maxLength: 8 })
const ours: Record<string, WindowAction> = {
  minimize: 'minimize',
  'toggle-maximize': 'toggleMaximize',
  close: 'close',
}

test.skipIf(MAIN === undefined)('every button press does to the window what main’s does', async () => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/window-controls.ts'))) as {
    performWindowControl: (window: Recorder, action: string) => boolean
    windowControlState: (window: Recorder, custom: boolean) => { isMaximized: boolean }
  }
  fc.assert(
    fc.property(presses, fc.boolean(), (actions, startMaximized) => {
      const mine = new Recorder()
      const theirs = new Recorder()
      mine.maximized = startMaximized
      theirs.maximized = startMaximized
      for (const action of actions) {
        controlWindow(mine, ours[action] ?? 'minimize')
        main.performWindowControl(theirs, action)
        expect(windowState(mine).maximized).toBe(main.windowControlState(theirs, true).isMaximized)
      }
      expect(mine.calls).toEqual(theirs.calls)
    }),
    { numRuns: 500 },
  )
})
