/**
 * The file channels and watches on real files inside a granted folder: listing hides dependency
 * trees, previews cap and detect binary, a write keeps a symlink's link, rename refuses to
 * replace, trash takes the entry (not what it links to), and everything outside the grant is
 * refused. Grants persist and the default project folder counts as one. Watches report edits, a
 * save that replaces the file, a deletion, and the final state after an event storm that turned
 * the watch into a poll; they stop when asked and when their window goes.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import {
  lstatSync,
  mkdirSync,
  readFileSync,
  readlinkSync,
  realpathSync,
  renameSync,
  rmSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import type { FsResult, WatchChange } from '@hermes/desktop-ipc'
import { JsonFile } from '../../main/json-file.ts'
import { FileOps } from '../../main/workspace/fs.ts'
import { grantsCodec, Workspaces } from '../../main/workspace/grants.ts'
import { WATCH_DEFAULTS, Watches } from '../../main/workspace/watch.ts'
import { eventually, scratch } from './fixtures/workspace.ts'

const dir = realpathSync(scratch('fs'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))
const root = join(dir, 'project')
const outside = join(dir, 'outside')
mkdirSync(join(root, 'src'), { recursive: true })
mkdirSync(join(root, 'node_modules', 'x'), { recursive: true })
mkdirSync(outside, { recursive: true })
writeFileSync(join(outside, 'secret.txt'), 'secret')
writeFileSync(join(root, 'src', 'main.py'), 'print("hi")\n')
writeFileSync(join(root, 'README.md'), '# hi\n')
symlinkSync(join(root, 'src'), join(root, 'src-link'))
symlinkSync(join(root, 'README.md'), join(root, 'readme-link'))
symlinkSync(outside, join(root, 'escape'))

const trashed: string[] = []
const grants = new Workspaces({
  saved: new JsonFile(join(dir, 'workspace-grants.json'), grantsCodec),
  projectDirFile: join(dir, 'project-dir.json'),
  home: dir,
})
const files = new FileOps({
  grants,
  home: dir,
  // Electron's shell.trashItem stands outside this test; record and move the entry aside.
  trash: async path => {
    trashed.push(path)
    renameSync(path, join(dir, `trashed-${trashed.length}`))
  },
})
const value = <T>(result: FsResult<T>): T => {
  if (!result.ok) throw new Error(`${result.error.kind}: ${result.error.message}`)
  return result.value
}
const kind = <T>(result: FsResult<T>): string => (result.ok ? 'ok' : result.error.kind)

describe('grants', () => {
  test('nothing is reachable before a grant; a grant persists; the default project folder is one', async () => {
    expect(kind(await files.list(root))).toBe('outside')
    expect(await grants.grant(join(root, '..', 'project'))).toBe(root)
    expect(JSON.parse(readFileSync(join(dir, 'workspace-grants.json'), 'utf8'))).toEqual({ roots: [root] })
    writeFileSync(join(dir, 'project-dir.json'), JSON.stringify({ dir: outside }))
    expect(await grants.roots()).toEqual([root, outside])
    expect(kind(await files.readText(join(outside, 'secret.txt')))).toBe('ok')
    writeFileSync(join(dir, 'project-dir.json'), '{}')
    expect(kind(await files.readText(join(outside, 'secret.txt')))).toBe('outside')
    expect(await grants.covering(join(root, 'src', 'main.py'))).toBe(root)
    expect(await grants.covering(outside)).toBeNull()
  })
})

describe('file channels inside a grant', () => {
  test('a listing: folders first, symlinks as what they point at, dependency trees hidden', async () => {
    const entries = value(await files.list(root))
    expect(entries.map(e => [e.name, e.kind])).toEqual([
      ['escape', 'directory'],
      ['src', 'directory'],
      ['src-link', 'directory'],
      ['readme-link', 'file'],
      ['README.md', 'file'],
    ])
    expect(entries[1]?.path).toBe(join(root, 'src'))
    expect(kind(await files.list(join(root, 'README.md')))).toBe('not-a-directory')
    expect(kind(await files.list(join(root, 'escape')))).toBe('outside')
    expect(kind(await files.list(join(root, 'gone')))).toBe('missing')
  })

  test('text previews cap at 512 KB and flag binary files; data URLs carry the type', async () => {
    writeFileSync(join(root, 'big.log'), 'x'.repeat(600 * 1024))
    writeFileSync(join(root, 'blob.bin'), Buffer.from([1, 0, 2]))
    const big = value(await files.readText(join(root, 'big.log')))
    expect([big.text.length, big.truncated, big.size, big.binary]).toEqual([
      512 * 1024,
      true,
      600 * 1024,
      false,
    ])
    expect(value(await files.readText(join(root, 'blob.bin'))).binary).toBe(true)
    const readme = value(await files.readDataUrl(join(root, 'README.md'), 'preview'))
    expect(readme).toMatchObject({ name: 'README.md', mime: 'text/markdown', size: 5 })
    expect(readme.dataUrl).toBe(`data:text/markdown;base64,${Buffer.from('# hi\n').toString('base64')}`)
    expect(kind(await files.readText(join(root, 'escape', 'secret.txt')))).toBe('outside')
    expect(kind(await files.readText(join(root, 'nope.txt')))).toBe('missing')
    expect(kind(await files.readText(join(root, 'src')))).toBe('not-a-file')
  })

  test('writing text: new files, in place for existing ones, through a symlink keeping it', async () => {
    expect(value(await files.writeText(join(root, 'IDEA.md'), 'idea'))).toBe(join(root, 'IDEA.md'))
    expect(readFileSync(join(root, 'IDEA.md'), 'utf8')).toBe('idea')
    value(await files.writeText(join(root, 'readme-link'), '# changed\n'))
    expect(readlinkSync(join(root, 'readme-link'))).toBe(join(root, 'README.md'))
    expect(readFileSync(join(root, 'README.md'), 'utf8')).toBe('# changed\n')
    expect(kind(await files.writeText(join(root, 'no-folder', 'x.md'), 'x'))).toBe('missing')
    expect(kind(await files.writeText(join(root, 'escape', 'secret.txt'), 'pwned'))).toBe('outside')
    expect(readFileSync(join(outside, 'secret.txt'), 'utf8')).toBe('secret')
  })

  test('rename in place, never over an existing entry; trash the entry itself', async () => {
    expect(value(await files.rename(join(root, 'IDEA.md'), 'PLAN.md'))).toBe(join(root, 'PLAN.md'))
    expect(kind(await files.rename(join(root, 'PLAN.md'), 'README.md'))).toBe('exists')
    // The symlink pointing out of the grant is in the grant: it can be renamed and trashed itself.
    expect(value(await files.rename(join(root, 'escape'), 'escape-2'))).toBe(join(root, 'escape-2'))
    expect(value(await files.trash(join(root, 'escape-2')))).toBeNull()
    expect(trashed).toEqual([join(root, 'escape-2')])
    expect(lstatSync(join(outside, 'secret.txt')).isFile()).toBe(true)
    expect(kind(await files.trash(root))).toBe('outside')
    expect(kind(await files.rename(root, 'other'))).toBe('outside')
  })

  test('the repository root of a path, at or above it', async () => {
    mkdirSync(join(root, '.git'), { recursive: true })
    expect(await files.gitRoot(join(root, 'src', 'main.py'))).toBe(root)
    expect(await files.gitRoot(outside)).toBeNull()
  })
})

describe('watches', () => {
  const changes: { windowId: number; change: WatchChange }[] = []
  let storms = 0
  const watches = new Watches({
    grants,
    options: {
      ...WATCH_DEFAULTS,
      quietMs: 50,
      maxWaitMs: 200,
      stormEvents: 20,
      pollMs: 100,
      platform: 'linux',
    },
    push: (windowId, change) => changes.push({ windowId, change }),
    onStorm: () => (storms += 1),
  })
  const seen = (id: string): WatchChange[] => changes.filter(c => c.change.id === id).map(c => c.change)

  test('a file: an edit, a save that replaces it, a deletion; then stop', async () => {
    const file = join(root, 'src', 'main.py')
    const id = value(await watches.start(1, file))
    writeFileSync(file, 'print("edited")\n')
    expect(await eventually(() => seen(id).length === 1, 2000)).toBe(true)
    writeFileSync(join(root, 'src', '.main.py.tmp'), 'print("saved")\n')
    renameSync(join(root, 'src', '.main.py.tmp'), file)
    expect(await eventually(() => seen(id).length === 2, 2000)).toBe(true)
    unlinkSync(file)
    expect(await eventually(() => seen(id).at(-1)?.exists === false, 2000)).toBe(true)
    watches.stop(1, id)
    writeFileSync(file, 'back\n')
    const count = seen(id).length
    await Bun.sleep(300)
    expect(seen(id).length).toBe(count)
    expect(seen(id)[0]).toEqual({ id, path: file, exists: true })
  })

  test('a storm turns the watch into a poll, and the final state still arrives', async () => {
    const folder = join(root, 'stormy')
    mkdirSync(folder)
    const id = value(await watches.start(2, folder))
    for (let i = 0; i < 200; i += 1) writeFileSync(join(folder, `f${i % 10}`), String(i))
    expect(await eventually(() => storms > 0, 2000)).toBe(true)
    await Bun.sleep(400)
    const before = seen(id).length
    writeFileSync(join(folder, 'final'), 'last')
    expect(await eventually(() => seen(id).length > before, 2000)).toBe(true)
    expect(seen(id).length).toBeLessThan(30)
  })

  test("a window's watches end with it; outside and missing paths are refused", async () => {
    const id = value(await watches.start(3, join(root, 'README.md')))
    const size = watches.size
    watches.forgetWindow(3)
    expect(watches.size).toBe(size - 1)
    writeFileSync(join(root, 'README.md'), 'after\n')
    await Bun.sleep(300)
    expect(seen(id)).toEqual([])
    expect(kind(await watches.start(1, outside))).toBe('outside')
    expect(kind(await watches.start(1, join(root, 'nothing')))).toBe('missing')
    watches.closeAll()
    expect(watches.size).toBe(0)
  })
})
