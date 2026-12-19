/**
 * Where the main window opens from a saved `window-state.json` (`main/settings.ts` reading the
 * file, `main/geometry.ts` `restoredBounds`/`defaultBounds`) against `main`'s own
 * sanitizeWindowState + computeWindowOptions (electron/window-state.ts, as its createWindow
 * calls them), over generated files and display layouts (one to three displays, each with a work
 * area inside its bounds) on each platform: the same size, and the same position or none.
 * Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Rect } from '../../main/geometry.ts'
import { defaultBounds, restoredBounds } from '../../main/geometry.ts'
import { Settings } from '../../main/settings.ts'
import { scratch } from '../integration/fixtures/workspace.ts'

const MAIN = process.env['HERMES_MAIN']

interface Display {
  readonly bounds: Rect
  readonly workArea: Rect
}
interface Options {
  readonly width: number
  readonly height: number
  readonly x?: number
  readonly y?: number
}
interface MainWindowState {
  sanitizeWindowState: (raw: unknown) => unknown
  computeWindowOptions: (state: unknown, displays: readonly Display[], platform: string) => Options
  windowSize: (mode: 'normal', workArea: Rect) => Options
}

const dir = scratch('window-restore-diff')
afterAll(() => rmSync(dir, { recursive: true, force: true }))
let n = 0

/** Displays side by side (or stacked), each with a taskbar or menu bar taken off one edge. */
const display = fc
  .record({
    width: fc.constantFrom(1280, 1366, 1920, 2560, 3840, 1024),
    height: fc.constantFrom(720, 768, 1080, 1440, 2160, 800),
    inset: fc.constantFrom(0, 24, 40, 48),
    edge: fc.constantFrom('top', 'bottom', 'left'),
  })
  .map(({ width, height, inset, edge }) => ({ width, height, inset, edge }))
const layout = fc
  .tuple(fc.array(display, { minLength: 1, maxLength: 3 }), fc.boolean())
  .map(([list, stacked]): Display[] => {
    let offset = 0
    return list.map(({ width, height, inset, edge }) => {
      const bounds = stacked ? { x: 0, y: offset, width, height } : { x: offset, y: 0, width, height }
      offset += stacked ? height : width
      const workArea =
        edge === 'top'
          ? { ...bounds, y: bounds.y + inset, height: height - inset }
          : edge === 'bottom'
            ? { ...bounds, height: height - inset }
            : { ...bounds, x: bounds.x + inset, width: width - inset }
      return { bounds, workArea }
    })
  })

const coordinate = fc.oneof(
  fc.integer({ min: -400, max: 9000 }),
  fc.constantFrom(0, 24, 40, 48, 1280, 1920, 2560),
  fc.double({ min: -100, max: 5000, noNaN: true }),
)
const length = fc.oneof(
  fc.integer({ min: 100, max: 4200 }),
  fc.constantFrom(1280, 1920, 2560, 1080, 1040, 1032),
)
const saved = fc.oneof(
  fc.record(
    {
      x: fc.oneof(coordinate, fc.constant(null), fc.constant('12')),
      y: fc.oneof(coordinate, fc.constant(null)),
      width: fc.oneof(length, fc.constant('900')),
      height: length,
      isMaximized: fc.oneof(fc.boolean(), fc.constant('true')),
      boundsCapturedFullScreen: fc.oneof(fc.boolean(), fc.constant(1)),
    },
    { requiredKeys: [] },
  ),
  fc.constant(null),
)

test.skipIf(MAIN === undefined)('a saved window opens where main opens it', async () => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/window-state.ts'))) as MainWindowState
  fc.assert(
    fc.property(
      saved,
      layout,
      fc.constantFrom('linux', 'win32', 'darwin'),
      fc.boolean(),
      (raw, displays, platform, exact) => {
        n += 1
        const userData = join(dir, String(n))
        mkdirSync(userData)
        // Half the cases save exactly a display's work area or bounds: main's legacy full-screen shape.
        const file =
          exact && raw !== null && displays[0] !== undefined
            ? { ...raw, ...(n % 2 === 0 ? displays[0].workArea : displays[0].bounds) }
            : raw
        if (file !== null) writeFileSync(join(userData, 'window-state.json'), JSON.stringify(file))
        const primary = displays[0]?.workArea ?? { x: 0, y: 0, width: 1920, height: 1080 }
        const geometry = new Settings(userData).window.get()
        const ours = geometry === null ? defaultBounds(primary) : restoredBounds(geometry, displays, platform)
        const state = file === null ? null : main.sanitizeWindowState(file)
        const theirs = main.computeWindowOptions(
          state ?? main.windowSize('normal', primary),
          displays,
          platform,
        )
        expect(ours).toEqual(theirs)
      },
    ),
    { numRuns: 2000 },
  )
})
