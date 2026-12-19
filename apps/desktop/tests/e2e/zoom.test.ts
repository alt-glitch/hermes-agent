/**
 * The UI scale survives what Chromium resets it on (`main/zoom-reassert.ts`, main's zoom.ts):
 * Chromium keeps zoom per URL and this app routes by the location hash, so an in-page navigation
 * to a route never zoomed showed it at 100% while Settings still read the chosen scale (main
 * #48658, #38854, #79863). The page's devicePixelRatio is the scale it is drawn at.
 */

import { afterAll, beforeAll, expect, test } from 'bun:test'
import { App, Driver, stopStandins, until } from './harness.ts'

let app: App
let d: Driver

beforeAll(async () => {
  app = await App.launch()
  d = new Driver(app, await app.firstPage())
})

afterAll(async () => {
  await app?.kill()
  if (app !== undefined) stopStandins(app.dir)
})

const ratio = (): Promise<number> => d.page.eval<number>('window.devicePixelRatio')

/** The page is drawn at 1.2 x its unzoomed ratio (zoom level 1), within `ms`. */
const atLevelOne = (base: number, what: string, ms: number): Promise<true> =>
  until(async () => (Math.abs((await ratio()) / base - 1.2) < 0.01 ? true : null), ms, what)

/** Moves the main frame to `route` (an in-page navigation) and resolves once it has. */
const visit = (route: string): Promise<unknown> =>
  d.page.eval(
    `new Promise(done => { window.addEventListener('hashchange', done, { once: true }); location.hash = ${JSON.stringify(route)} })`,
  )

test('a hash route the window never zoomed on keeps the chosen scale', async () => {
  const base = await ratio()
  await d.invoke('settings.set', { zoomLevel: 1 })
  await atLevelOne(base, 'the zoom', 10_000)
  // Each route is a URL of its own to Chromium.
  await visit('#/settings?tab=appearance')
  await atLevelOne(base, 'the scale on a settings route', 5000)
  await visit('#/chat/new')
  await atLevelOne(base, 'the scale on a chat route', 5000)
  await visit('#/')
  await atLevelOne(base, 'the scale back home', 5000)
  expect((await d.invoke<{ zoomLevel: number }>('settings.get')).zoomLevel).toBe(1)
  await d.invoke('settings.set', { zoomLevel: 0 })
})
