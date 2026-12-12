import { afterAll, expect, test } from 'bun:test'
import { existsSync, readFileSync, readdirSync, rmSync, statSync } from 'node:fs'
import { basename, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { BrowserPreviews } from '../../main/workspace/browser-previews.ts'
import { scratch } from './fixtures/workspace.ts'

const root = scratch('preview')
afterAll(() => rmSync(root, { recursive: true, force: true }))

test('the browser opens only an isolated document, with markup confined to the inner frame', async () => {
  const paths: string[] = []
  const previews = new BrowserPreviews(root, async url => {
    const file = fileURLToPath(url)
    paths.push(file)
    expect(dirname(dirname(file))).toBe(root)
    expect(basename(file)).toBe('index.html')
    const document = readFileSync(file, 'utf8')
    expect(document).toContain('<iframe sandbox="allow-scripts"')
    expect(document).toContain('default-src')
    expect(document).not.toContain('<script>')
    expect(document).not.toContain('allow-same-origin')
    expect(document).toContain('&quot;&gt;&lt;/iframe&gt;&lt;script&gt;')
    if (process.platform !== 'win32') expect(statSync(file).mode & 0o077).toBe(0)
  })
  const content = '"></iframe><script>bad()</script>'
  await Promise.all([previews.open(content), previews.open(content)])
  expect(new Set(paths).size).toBe(2)
  expect(paths.every(path => existsSync(path))).toBe(true)
  await previews.close()
  expect(paths.some(path => existsSync(path))).toBe(false)
  await expect(previews.open(content)).rejects.toThrow('closing')
})

test('a refused browser launch leaves no temporary document', async () => {
  const previews = new BrowserPreviews(root, async () => {
    throw new Error('No browser')
  })
  await expect(previews.open('<h1>Private preview</h1>')).rejects.toThrow('No browser')
  expect(readdirSync(root)).toEqual([])
  await previews.close()
})
