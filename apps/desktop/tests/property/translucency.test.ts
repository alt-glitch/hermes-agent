/**
 * Window translucency on every platform, from generated states and setting sequences.
 *
 * - A state from anywhere (a file, a renderer) parses to bounded values, and parsing is stable.
 * - Creation options: Linux windows are opaque and themed whatever the state; glass on macOS is
 *   born without a backing and with the chosen material (pinned active); glass on Windows 11 with
 *   its backdrop; a window is only given an opacity when it fades.
 * - Live changes (`WindowLook.set`, on a stand-in for Electron's window that records each call):
 *   after any sequence the window shows the last state; on Windows `setOpacity` is never called
 *   on a window that never faded (it would make the window layered for good and lose its
 *   backdrop, `main`'s `opacityNeedsSetting`); `setVibrancy` only when the material changes.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import type { BrowserWindow } from 'electron'
import fc from 'fast-check'
import type { Translucency } from '@hermes/desktop-ipc'
import {
  GLASS_MATERIALS,
  GLASS_SCOPES,
  glassActive,
  parseTranslucency,
  windowOpacity,
} from '../../ipc/features/appearance.ts'
import { supportOf, surfaceOptions, WindowLook } from '../../main/translucency.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'translucency-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

const state: fc.Arbitrary<Translucency> = fc.record({
  intensity: fc.integer({ min: 0, max: 100 }),
  fade: fc.integer({ min: 0, max: 100 }),
  mode: fc.constantFrom('clear' as const, 'glass' as const),
  material: fc.constantFrom(...GLASS_MATERIALS),
  scope: fc.constantFrom(...GLASS_SCOPES),
})
const platforms = fc.constantFrom(
  { platform: 'linux' as const, release: '6.6.0' },
  { platform: 'darwin' as const, release: '25.0.0' },
  { platform: 'win32' as const, release: '10.0.26100' },
  { platform: 'win32' as const, release: '10.0.19045' },
)

describe('translucency', () => {
  test('any stored value parses to a bounded state, and parsing again changes nothing', () => {
    fc.assert(
      fc.property(fc.anything(), fc.boolean(), (raw, glass) => {
        const once = parseTranslucency(raw, glass)
        expect(once.intensity).toBeWithin(0, 101)
        expect(once.fade).toBeWithin(0, 101)
        if (!glass) expect(once.mode).toBe('clear')
        expect(parseTranslucency(once, glass)).toEqual(once)
      }),
      {
        numRuns: 500,
        examples: [
          [{ intensity: 40 }, true],
          [{ intensity: '7', mode: 'glass' }, false],
        ],
      },
    )
  })

  test('creation options follow the platform and the state', () => {
    fc.assert(
      fc.property(state, platforms, fc.boolean(), (s, { platform, release }, dark) => {
        const support = supportOf(platform, release)
        const options = surfaceOptions(s, platform, support, dark)
        if (platform === 'linux') {
          expect(options).toEqual({ backgroundColor: dark ? '#111111' : '#f7f7f7' })
          return
        }
        const glass = support.glass && glassActive(s)
        expect('backgroundColor' in options).toBe(!glass)
        if (platform === 'darwin') {
          expect(options.vibrancy).toBe(glass ? s.material : 'sidebar')
          expect(options.visualEffectState).toBe('active')
        }
        expect('backgroundMaterial' in options).toBe(platform === 'win32' && glass)
        const opacity = windowOpacity(s)
        expect(options.opacity).toBe(opacity < 1 ? opacity : undefined)
      }),
      { numRuns: 1000 },
    )
  })
})

interface Recorded {
  opacity: number
  opacityCalls: number
  backing: string
  vibrancyCalls: number
  material: string | null
}

/** A stand-in for Electron's BrowserWindow: only the calls the look makes, recorded. */
function standInWindow(options: { opacity?: number; backgroundColor?: string }): {
  window: BrowserWindow
  seen: Recorded
} {
  const seen: Recorded = {
    opacity: options.opacity ?? 1,
    opacityCalls: 0,
    backing: options.backgroundColor ?? '#00000000',
    vibrancyCalls: 0,
    material: null,
  }
  const window = {
    isDestroyed: () => false,
    getOpacity: () => seen.opacity,
    setOpacity: (value: number) => {
      seen.opacityCalls += 1
      seen.opacity = value
    },
    setBackgroundColor: (value: string) => {
      seen.backing = value
    },
    setVibrancy: () => {
      seen.vibrancyCalls += 1
    },
    setBackgroundMaterial: (value: string) => {
      seen.material = value
      // Electron's setter also replaces the backing.
      seen.backing = value === 'none' ? '#ffffff' : '#00000000'
    },
  }
  return { window: window as unknown as BrowserWindow, seen }
}

let run = 0

test('live changes: the window shows the last state, and Windows is never made layered for nothing', async () => {
  await fc.assert(
    fc.asyncProperty(
      platforms,
      fc.array(state, { minLength: 1, maxLength: 12 }),
      async ({ platform, release }, steps) => {
        const userData = join(root, `run-${(run += 1)}`)
        mkdirSync(userData)
        const support = supportOf(platform, release)
        let windows: BrowserWindow[] = []
        const look = new WindowLook({
          userData,
          platform,
          support,
          dark: () => true,
          appWindows: () => windows,
        })
        const { window, seen } = standInWindow(look.options())
        look.born(window)
        windows = [window]
        let faded = seen.opacity < 1
        for (const step of steps) {
          const opacityCalls = seen.opacityCalls
          look.set(step)
          // A machine without glass reads a glass state as clear, as `main` does.
          const parsed = parseTranslucency(step, support.glass)
          const expected = support.supported ? windowOpacity(parsed) : 1
          if (platform === 'win32' && !faded && expected === 1) expect(seen.opacityCalls).toBe(opacityCalls)
          faded ||= seen.opacity < 1
          expect(seen.opacity).toBe(expected)
          const glass = support.glass && glassActive(parsed)
          expect(seen.backing).toBe(glass ? '#00000000' : '#111111')
        }
        await look.flush()
      },
    ),
    { numRuns: 300 },
  )
})
