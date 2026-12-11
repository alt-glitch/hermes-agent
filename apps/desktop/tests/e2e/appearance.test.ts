/**
 * The window's look on Linux, in the real app: translucency is not offered here (`main` hides the
 * setting off macOS and Windows), so whatever state the renderer sends, the window is never faded
 * on the X display (no `_NET_WM_WINDOW_OPACITY`); the state is still kept in `translucency.json`
 * under `main`'s name and shape. The pinned theme survives a relaunch through `native-theme.json`,
 * so a dark app on a light desktop paints its first window dark. A file `main` wrote (a v1 state
 * with a lever and no mode) loads.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { App, Driver, stopStandins, until } from './harness.ts'
import type { Page } from './harness.ts'

const apps: App[] = []
afterEach(async () => {
  for (const app of apps.splice(0)) {
    await app.kill()
    stopStandins(app.dir)
  }
})

async function launch(dir?: string, prepare?: (userData: string) => void): Promise<Driver> {
  const app = await App.launch(
    dir === undefined && prepare === undefined
      ? {}
      : {
          ...(dir === undefined ? {} : { dir }),
          prepare: home => {
            const userData = join(home, '..', 'user-data')
            mkdirSync(userData, { recursive: true })
            prepare?.(userData)
          },
        },
  )
  apps.push(app)
  return new Driver(app, await app.firstPage())
}

/** The X window ids at the page's place and size (the frame and its client). */
async function xWindows(page: Page): Promise<string[]> {
  const [x, y, width, height] = await page.eval<number[]>(
    '[window.screenX, window.screenY, window.outerWidth, window.outerHeight]',
  )
  const tree = spawnSync('xwininfo', ['-root', '-tree'], { encoding: 'utf8' }).stdout
  return tree
    .split('\n')
    .filter(line => line.includes(` ${width}x${height}+`) && line.includes(`+${x}+${y}`))
    .map(line => line.trim().split(' ')[0] ?? '')
}

const opacityOf = (id: string): string =>
  spawnSync('xprop', ['-id', id, '_NET_WM_WINDOW_OPACITY'], { encoding: 'utf8' }).stdout.trim()

const clear80 = { intensity: 80, fade: 0, mode: 'clear', material: 'under-window', scope: 'sidebar' }

describe('the window look on Linux', () => {
  test('translucency is unsupported here: the window is never faded, the state is kept', async () => {
    const d = await launch()
    const boot = await d.page.eval<{ translucency: unknown }>('window.hermes.boot')
    expect(boot.translucency).toEqual({
      supported: false,
      glass: false,
      state: { intensity: 0, fade: 0, mode: 'clear', material: 'under-window', scope: 'sidebar' },
    })
    await d.send('appearance.translucency', clear80)
    const file = join(d.app.userData, 'translucency.json')
    const kept = await until(
      () => (existsSync(file) ? (JSON.parse(readFileSync(file, 'utf8')) as unknown) : null),
      5000,
      'translucency.json',
    )
    expect(kept).toEqual(clear80)
    const ids = await xWindows(d.page)
    expect(ids.length).toBeGreaterThan(0)
    for (const id of ids) expect(opacityOf(id)).toContain('not found')
  }, 60_000)

  test('the pinned theme and the translucency state survive a relaunch; main-written files load', async () => {
    const first = await launch(undefined, userData =>
      // A v1 state from `main`: a lever and no mode (it has been clear all along).
      writeFileSync(join(userData, 'translucency.json'), JSON.stringify({ intensity: 40 })),
    )
    const before = await first.page.eval<{ translucency: { state: { intensity: number; mode: string } } }>(
      'window.hermes.boot',
    )
    expect(before.translucency.state).toMatchObject({ intensity: 40, mode: 'clear' })
    await first.send('window.setAppearance', { theme: 'dark' })
    const themeFile = join(first.app.userData, 'native-theme.json')
    await until(() => (existsSync(themeFile) ? true : null), 5000, 'native-theme.json')
    expect(JSON.parse(readFileSync(themeFile, 'utf8'))).toEqual({ themeSource: 'dark' })
    await first.send('app.quit')
    expect(await first.app.exited).toBe(0)
    const second = await launch(first.app.dir)
    const after = await second.page.eval<{ dark: boolean }>('window.hermes.boot')
    expect(after.dark).toBe(true)
  }, 60_000)
})
