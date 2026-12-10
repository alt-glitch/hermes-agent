/**
 * `hermes-media://` on real files: whole files and byte ranges (what a seeking video asks for),
 * unsatisfiable ranges, and refusals for anything that is not a media file, whatever the path.
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { byteRange, mediaResponse } from '../../main/media.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'media-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
const video = join(root, 'clip one.mp4')
writeFileSync(video, Buffer.from('0123456789'))
writeFileSync(join(root, '.env'), 'SECRET=1')
const url = (path: string): string => `hermes-media://stream/${encodeURIComponent(path)}`
const get = (path: string, range?: string): Promise<Response> =>
  mediaResponse(new Request(url(path), range === undefined ? {} : { headers: { range } }))

test('whole files and byte ranges', async () => {
  const whole = await get(video)
  expect(whole.status).toBe(200)
  expect(whole.headers.get('content-type')).toBe('video/mp4')
  expect(await whole.text()).toBe('0123456789')
  const middle = await get(video, 'bytes=2-5')
  expect(middle.status).toBe(206)
  expect(middle.headers.get('content-range')).toBe('bytes 2-5/10')
  expect(await middle.text()).toBe('2345')
  expect(await (await get(video, 'bytes=7-')).text()).toBe('789')
  expect(await (await get(video, 'bytes=-3')).text()).toBe('789')
  expect((await get(video, 'bytes=20-30')).status).toBe(416)
  // Several ranges are not served as such: the whole file comes back.
  expect((await get(video, 'bytes=0-1,4-5')).status).toBe(200)
  expect(byteRange('bytes=0-99', 10)).toEqual({ start: 0, end: 9 })
})

test('anything that is not a media file is refused, wherever it is', async () => {
  expect((await get(join(root, '.env'))).status).toBe(404)
  expect((await get('/etc/passwd')).status).toBe(404)
  expect((await get(join(root, 'missing.png'))).status).toBe(404)
  expect(
    (await mediaResponse(new Request(`hermes-media://remote/${encodeURIComponent(video)}`))).status,
  ).toBe(404)
})
