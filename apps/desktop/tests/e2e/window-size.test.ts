/**
 * First-run onboarding sizes the main window for its setup chat and gives the size back
 * (`window.size`, main's window-growth.ts). From main's history: the window returns where it was
 * before onboarding (af4a05154e), and the size the app chose is never saved as the user's
 * placement, or the app reopened as a small chat (117ce0b69c).
 */

import { afterEach, expect, test } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { App, Driver, stopStandins, until } from './harness.ts'

let apps: App[] = []

afterEach(async () => {
  for (const app of apps) app.process.kill('SIGKILL')
  await Promise.all(apps.map(app => app.exited))
  for (const app of apps) stopStandins(app.dir)
  apps = []
})

const size = (d: Driver): Promise<[number, number]> =>
  d.page.eval<[number, number]>('[window.outerWidth, window.outerHeight]')

const sizeIs = (
  d: Driver,
  want: (w: number, h: number) => boolean,
  what: string,
): Promise<[number, number]> =>
  until<[number, number]>(
    async () => {
      const [w, h] = await size(d)
      return want(w, h) ? [w, h] : null
    },
    10_000,
    what,
  )

test('onboarding shrinks the window for the setup chat, gives the old size back, and never saves its own', async () => {
  const first = await App.launch()
  apps.push(first)
  const d = new Driver(first, await first.firstPage())
  const [w0, h0] = await sizeIs(d, w => w > 0, 'the first window')

  await d.send('window.size', { mode: 'onboarding' })
  const [w1, h1] = await sizeIs(d, (w, h) => w !== w0 || h !== h0, 'the setup chat size')
  expect(w1).toBeLessThanOrEqual(960)
  expect(h1).toBeLessThanOrEqual(1000)

  // Quit while onboarding has the window: the app-chosen size is not the user's placement.
  await d.send('app.quit')
  expect(await first.exited).toBe(0)
  const file = join(first.userData, 'window-state.json')
  // No file at all is fine too: nothing was saved.
  if (existsSync(file))
    expect((JSON.parse(readFileSync(file, 'utf8')) as { width: number }).width).not.toBe(w1)

  const second = await App.launch({ dir: first.dir })
  apps.push(second)
  const again = new Driver(second, await second.firstPage())
  const [w2, h2] = await sizeIs(again, w => w > 0, 'the reopened window')
  expect([w2, h2]).not.toEqual([w1, h1])
  await again.send('window.size', { mode: 'onboarding' })
  await sizeIs(again, (w, h) => w !== w2 || h !== h2, 'the setup chat size again')
  await again.send('window.size', { mode: 'normal' })
  expect(await sizeIs(again, (w, h) => w === w2 && h === h2, 'the size before onboarding')).toEqual([w2, h2])
})
