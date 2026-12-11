/**
 * `hermes-media://` on real files: whole files and byte ranges (what a seeking video asks for),
 * unsatisfiable ranges, and refusals for anything that is not a media file, whatever the path.
 * `hermes-media://remote` against the real backend's `/api/files/stream` (the worktree's
 * `hermes gateway ensure`, its token read from the endpoint file as a saved remote holds one).
 */

import { afterAll, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { byteRange, mediaHandler, type MediaSource } from '../../main/media.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'media-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
const video = join(root, 'clip one.mp4')
writeFileSync(video, Buffer.from('0123456789'))
writeFileSync(join(root, '.env'), 'SECRET=1')
const url = (path: string, where = 'stream'): string => `hermes-media://${where}/${encodeURIComponent(path)}`
const local = mediaHandler(async () => ({ kind: 'local' }))
const get = (path: string, range?: string): Promise<Response> =>
  local(new Request(url(path), range === undefined ? {} : { headers: { range } }))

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
  // A connection with no media route (an SSH host) serves nothing rather than this disk.
  expect((await mediaHandler(async () => null)(new Request(url(video, 'remote')))).status).toBe(404)
})

test('remote media on a local backend reads this disk', async () => {
  const response = await local(new Request(url(video, 'remote'), { headers: { range: 'bytes=0-3' } }))
  expect(response.status).toBe(206)
  expect(await response.text()).toBe('0123')
})

const HERMES = join(import.meta.dir, '..', '..', '..', '..', '.venv', 'bin', 'hermes')

test.skipIf(!existsSync(HERMES))(
  "remote media goes through the backend's /api/files/stream with the bearer and the range",
  async () => {
    const home = join(root, 'home')
    mkdirSync(home)
    const env = { ...process.env, HERMES_HOME: home }
    const ensured = spawnSync(HERMES, ['gateway', 'ensure', '--json'], {
      env,
      encoding: 'utf8',
      timeout: 60_000,
    })
    const record = JSON.parse(readFileSync(join(home, 'rpc', 'endpoint.json'), 'utf8')) as {
      token: string
      http_origin: string
      process: { pid: number }
    }
    try {
      expect(JSON.parse(ensured.stdout).state).toBe('ready')
      const source: MediaSource = { kind: 'remote', base: record.http_origin, token: record.token }
      const remote = mediaHandler(async () => source)
      const ranged = await remote(new Request(url(video, 'remote'), { headers: { range: 'bytes=2-5' } }))
      expect(ranged.status).toBe(206)
      expect(ranged.headers.get('content-range')).toBe('bytes 2-5/10')
      expect(await ranged.text()).toBe('2345')
      const whole = await remote(new Request(url(video, 'remote')))
      expect(whole.status).toBe(200)
      expect(await whole.text()).toBe('0123456789')
      // A wrong bearer is the server's refusal, passed through.
      const wrong = mediaHandler(async () => ({ ...source, token: 'wrong' }))
      expect((await wrong(new Request(url(video, 'remote')))).status).toBe(401)
    } finally {
      process.kill(record.process.pid, 'SIGTERM')
    }
  },
  90_000,
)
