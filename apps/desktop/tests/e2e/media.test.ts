/** A page shows local media through `hermes-media://` (ranges are covered by tests/integration/media.test.ts). */

import { afterAll, expect, test } from 'bun:test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { App, stopStandins } from './harness.ts'

let app: App | undefined
afterAll(async () => {
  await app?.kill()
  if (app !== undefined) stopStandins(app.dir)
})

const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
)
const load = (url: string): string =>
  `new Promise(resolve => { const img = new Image(); img.onload = () => resolve(img.naturalWidth); img.onerror = () => resolve(-1); img.src = ${JSON.stringify(url)} })`

test('the page shows a local image through the scheme, and nothing that is not media', async () => {
  app = await App.launch()
  const page = await app.firstPage()
  const image = join(app.dir, 'chart one.png')
  writeFileSync(image, PNG)
  expect(await page.eval<number>(load(`hermes-media://stream/${encodeURIComponent(image)}`))).toBe(1)
  // The same bytes under a name that is not media are refused.
  const disguised = join(app.home, 'auth.json')
  writeFileSync(disguised, PNG)
  expect(await page.eval<number>(load(`hermes-media://stream/${encodeURIComponent(disguised)}`))).toBe(-1)
  page.close()
})
