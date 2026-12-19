/**
 * What the app's own page may use without a prompt, in the real app (`main/permissions.ts`, main's
 * media-capture-permission.ts): notifications, clipboard reads (the composer pastes images),
 * microphone and camera (the OS's own permission still applies), fullscreen; nothing else, such as
 * the location or MIDI. The page asks through the web platform, as the renderer does.
 */

import { afterAll, beforeAll, expect, test } from 'bun:test'
import { App, Driver, stopStandins } from './harness.ts'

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

const state = (name: string): Promise<string> =>
  d.page.eval<string>(
    `navigator.permissions.query({ name: ${JSON.stringify(name)} }).then(s => s.state, e => 'error: ' + e.message)`,
  )

test("the app's page holds notifications, clipboard reads, microphone and camera; not the location or MIDI", async () => {
  expect(await d.page.eval<string>('Notification.permission')).toBe('granted')
  expect(await state('notifications')).toBe('granted')
  expect(await state('clipboard-read')).toBe('granted')
  expect(await state('microphone')).toBe('granted')
  expect(await state('camera')).toBe('granted')
  expect(await state('geolocation')).toBe('denied')
  expect(await state('midi')).toBe('denied')
})

test('a clipboard read needs no prompt', async () => {
  // The clipboard API wants a focused document; a virtual display may not focus the window.
  await d.page.call('Emulation.setFocusEmulationEnabled', { enabled: true })
  // The page writes then reads its own text: a read that needed a prompt would reject here.
  expect(
    await d.page.eval<string>(
      `navigator.clipboard.writeText('from the page').then(() => navigator.clipboard.readText(), e => 'error: ' + e.message)`,
    ),
  ).toBe('from the page')
})
