import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { saveExport } from '../../main/files.ts'
import { saveWebImage } from '../../main/web-image.ts'

const tmp = process.env['DESKTOP_TEST_TMP'] ?? tmpdir()
mkdirSync(tmp, { recursive: true })
const root = mkdtempSync(join(tmp, 'web-image-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

const origin = 'https://images.example/'
const pixel = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII=',
  'base64',
)
const image = () => new Response(pixel, { headers: { 'content-type': 'image/PNG; charset=binary' } })

test('saves the original bytes only at the chosen path, with an extension for a signed image', async () => {
  const path = join(root, 'selected.png')
  const url = origin + 'nested/59cdb?token=example'
  const saved = await saveWebImage(
    url,
    async name => {
      expect(name).toBe('59cdb.png')
      return path
    },
    async (source, options) => {
      expect(source.href).toBe(url)
      expect(options.credentials).toBe('omit')
      expect(options.redirect).toBe('error')
      expect(options.signal).toBeDefined()
      return image()
    },
  )
  expect(saved).toBe(true)
  expect(readFileSync(path)).toEqual(pixel)
})

test('a cancelled save writes nothing and names cannot supply a folder, device or executable extension', async () => {
  const before = readdirSync(root)
  for (const suffix of ['%2f..%2foutside.exe', 'con.png', '%zz', '', 'a%5cb.cmd']) {
    const saved = await saveWebImage(
      origin + suffix,
      async name => {
        expect(name).toMatch(/^[\w-]+\.png$/)
        expect(name).not.toBe('con.png')
        return null
      },
      async () => image(),
    )
    expect(saved).toBe(false)
  }
  expect(readdirSync(root)).toEqual(before)
})

test('local paths, credentials, redirects, non-images and oversized bodies never reach the save dialog', async () => {
  let dialogs = 0
  let requests = 0
  const choose = async () => {
    dialogs++
    return null
  }
  for (const raw of [
    'file:///tmp/foo.png',
    'data:image/png,xx',
    'http://one:two@images.example',
    origin.slice(0, 8),
  ]) {
    await expect(
      saveWebImage(raw, choose, async () => {
        requests++
        return image()
      }),
    ).rejects.toThrow()
  }
  expect(requests).toBe(0)
  const headers = { 'content-type': 'image/jpeg', 'content-length': '5' }
  let cancelled = false
  const over = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new Uint8Array(25 << 20))
      controller.enqueue(new Uint8Array(1))
    },
    cancel() {
      cancelled = true
    },
  })
  for (const response of [
    new Response('redirect', { status: 302, headers }),
    new Response('not found', { status: 404, headers }),
    new Response('<html>'),
    new Response('', { headers }),
    new Response(over, { headers }),
  ]) {
    await expect(saveWebImage(origin, choose, async () => response)).rejects.toThrow()
  }
  expect(dialogs).toBe(0)
  expect(cancelled).toBe(true)
  expect(over.locked).toBe(false)
})

test('a partial export or full disk preserves the destination, a retry preserves permissions', async () => {
  const path = join(root, 'existing.png')
  writeFileSync(path, 'original', { mode: 0o640 })
  const mode = statSync(path).mode & 0o777
  const before = readdirSync(root)
  const full = Object.assign(new Error('disk full'), { code: 'ENOSPC' })
  await expect(
    saveExport(path, async file => {
      await file.writeFile(pixel.subarray(0, 8))
      throw full
    }),
  ).rejects.toBe(full)
  expect(readFileSync(path, 'utf8')).toBe('original')
  expect(readdirSync(root)).toEqual(before)
  expect(
    await saveWebImage(
      origin,
      async () => path,
      async () => image(),
    ),
  ).toBe(true)
  expect(readFileSync(path)).toEqual(pixel)
  expect(statSync(path).mode & 0o777).toBe(mode)
  expect(readdirSync(root)).toEqual(before)
})

test('another save to the same name while the image is staged wins', async () => {
  const path = join(root, 'raced.png')
  const before = readdirSync(root)
  await expect(
    saveExport(path, async file => {
      await file.writeFile(pixel)
      writeFileSync(path, 'other save')
    }),
  ).rejects.toThrow('changed during export')
  expect(readFileSync(path, 'utf8')).toBe('other save')
  expect(readdirSync(root).toSorted()).toEqual([...before, 'raced.png'].toSorted())
})
