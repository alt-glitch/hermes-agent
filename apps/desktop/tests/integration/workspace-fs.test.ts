/**
 * The file channels and watches on real files: listing hides dependency trees, previews cap and
 * detect binary, a write keeps a symlink's link, rename refuses to replace, trash takes the entry
 * (not what it links to). Any folder opens, as in `main`: a symlink out of the project is
 * followed, and the result names the path as the user named it. Watches report edits, a save
 * that replaces the file, a deletion, and the final state after an event storm that turned the
 * watch into a poll; they stop when asked and when their window goes.
 */

import { afterAll, beforeEach, describe, expect, spyOn, test } from 'bun:test'
import {
  chmodSync,
  existsSync,
  fstatSync,
  linkSync,
  lstatSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  readlinkSync,
  realpathSync,
  renameSync,
  rmSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
  writeSync,
} from 'node:fs'
import { type FileHandle, open } from 'node:fs/promises'
import { dirname, join, relative } from 'node:path'
import type { FsResult, WatchChange } from '@hermes/desktop-ipc'
import { FileOps, mimeOf } from '../../main/workspace/fs.ts'
import { saveText } from '../../main/workspace/save-text.ts'
import { WATCH_DEFAULTS, Watches } from '../../main/workspace/watch.ts'
import { eventually, scratch } from './fixtures/workspace.ts'

const dir = realpathSync(scratch('fs'))
afterAll(() => rmSync(dir, { recursive: true, force: true }))
// Each test gets its own project (and a folder outside it): tests change the files they use, so none may
// depend on another having run, or not, before it (shuffled runs).
let root = ''
let outside = ''
let projects = 0
beforeEach(() => {
  const base = join(dir, `t${(projects += 1)}`)
  root = join(base, 'project')
  outside = join(base, 'outside')
  mkdirSync(join(root, 'src'), { recursive: true })
  mkdirSync(join(root, 'node_modules', 'x'), { recursive: true })
  mkdirSync(outside, { recursive: true })
  writeFileSync(join(outside, 'secret.txt'), 'secret')
  writeFileSync(join(root, 'src', 'main.py'), 'print("hi")\n')
  writeFileSync(join(root, 'README.md'), '# hi\n')
  symlinkSync(join(root, 'src'), join(root, 'src-link'))
  symlinkSync(join(root, 'README.md'), join(root, 'readme-link'))
  symlinkSync(outside, join(root, 'escape'))
  trashed.length = 0
})

const trashed: string[] = []
let trashes = 0
const files = new FileOps({
  home: dir,
  dataUrlMaxMb: () => 16,
  // Electron's shell.trashItem stands outside this test; record and move the entry aside.
  trash: async path => {
    trashed.push(path)
    renameSync(path, join(dir, `trashed-${(trashes += 1)}`))
  },
})
const value = <T>(result: FsResult<T>): T => {
  if (!result.ok) throw new Error(`${result.error.kind}: ${result.error.message}`)
  return result.value
}
const kind = <T>(result: FsResult<T>): string => (result.ok ? 'ok' : result.error.kind)

describe('any folder opens', () => {
  test('a folder in no project, by `~` and through `..`, with no grant asked', async () => {
    expect(value(await files.readText(`~/${relative(dir, outside)}/secret.txt`)).text).toBe('secret')
    expect(value(await files.list(join(root, '..', 'outside'))).map(e => e.name)).toEqual(['secret.txt'])
  })
})

describe('file channels', () => {
  test('local audio and video deliveries select the appropriate player', () => {
    expect(mimeOf('spoken.opus')).toBe('audio/ogg')
    expect(mimeOf('song.FLAC')).toBe('audio/flac')
    expect(mimeOf('scene.m4v')).toBe('video/mp4')
    expect(mimeOf('clip.mkv')).toBe('video/x-matroska')
    expect(mimeOf('clip.avi')).toBe('video/x-msvideo')
  })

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
    // A symlink out of the project is followed; the entries are named under the link.
    expect(value(await files.list(join(root, 'escape')))).toEqual([
      { name: 'secret.txt', path: join(root, 'escape', 'secret.txt'), kind: 'file' },
    ])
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
    const readme = value(await files.readDataUrl(join(root, 'README.md')))
    expect(readme).toMatchObject({ name: 'README.md', mime: 'text/markdown', size: 5 })
    expect(readme.dataUrl).toBe(`data:text/markdown;base64,${Buffer.from('# hi\n').toString('base64')}`)
    // The preview cap is the setting; an attachment has main's own (256 MB), so a file past the
    // preview cap can still be sent (main readFileDataUrlForAttach, main.ts:15498).
    const small = new FileOps({ home: dir, dataUrlMaxMb: () => 1, trash: async () => {} })
    writeFileSync(join(root, 'archive.zip'), Buffer.alloc(1024 * 1024 + 1))
    expect(kind(await small.readDataUrl(join(root, 'archive.zip')))).toBe('too-large')
    expect(value(await small.readDataUrl(join(root, 'archive.zip'), true)).size).toBe(1024 * 1024 + 1)
    expect(value(await files.readText(join(root, 'escape', 'secret.txt'))).text).toBe('secret')
    expect(kind(await files.readText(join(root, 'nope.txt')))).toBe('missing')
    expect(kind(await files.readText(join(root, 'src')))).toBe('not-a-file')
  })

  test('editing refuses changed, deleted or partially read files and serializes overlapping saves', async () => {
    const path = join(root, 'edited.txt')
    writeFileSync(path, 'before')
    expect(kind(await files.writeText(path, 'replacement', 'bef'))).toBe('changed')
    expect(kind(await files.writeText(path, 'replacement', 'BEFORE'))).toBe('changed')
    const writes = await Promise.all(['A', 'B'].map(text => files.writeText(path, text, 'before')))
    expect(writes.filter(result => result.ok)).toHaveLength(1)
    const saved = readFileSync(path, 'utf8')
    expect(['A', 'B']).toContain(saved)
    unlinkSync(path)
    expect(kind(await files.writeText(path, 'new', saved))).toBe('changed')
    expect(existsSync(path)).toBe(false)
  })

  test('competing editors of two hard links cannot both save against the same bytes', async () => {
    const target = join(root, 'same-contents.txt')
    const alias = join(root, 'other-name.txt')
    writeFileSync(target, 'start', { mode: 0o640 })
    linkSync(target, alias)
    const [left, right] = await Promise.all([
      files.writeText(target, 'A', 'start'),
      files.writeText(alias, 'B', 'start'),
    ])
    expect([kind(left), kind(right)].toSorted()).toEqual(['changed', 'ok'])
    expect(readFileSync(target, 'utf8')).toBe(left.ok ? 'A' : 'B')
    expect(readFileSync(alias, 'utf8')).toBe(readFileSync(target, 'utf8'))
    if (process.platform !== 'win32') expect(lstatSync(alias).mode & 0o777).toBe(0o640)
  })

  test('a replacement with identical bytes cannot inherit a save, even during new file creation', async () => {
    const path = join(root, 'replaced')
    writeFileSync(path, 'same')
    const first = lstatSync(path, { bigint: true })
    renameSync(path, path + '-old')
    writeFileSync(path, 'same')
    expect(await saveText(path, first, 'overwrite', 'same')).toBe(false)
    expect(await saveText(path, null, 'new')).toBe(false)
    expect(readFileSync(path, 'utf8')).toBe('same')
  })

  test('an empty editor remains a checked save in both directions', async () => {
    const path = join(root, 'empty.md')
    writeFileSync(path, 'original')
    expect(kind(await files.writeText(path, '', 'original'))).toBe('ok')
    expect(readFileSync(path, 'utf8')).toBe('')
    expect(kind(await files.writeText(path, 'restored', ''))).toBe('ok')
    expect(kind(await files.writeText(path, 'later', ''))).toBe('changed')
    expect(readFileSync(path, 'utf8')).toBe('restored')
  })

  test('creating through a relative dangling link keeps it, but saving a deleted edit never recreates it', async () => {
    const link = join(root, 'draft-link')
    const path = join(root, 'src', 'draft.md')
    symlinkSync(join('src', 'draft.md'), link)
    expect(kind(await files.writeText(link, 'draft', 'old'))).toBe('changed')
    expect(existsSync(path)).toBe(false)
    expect(value(await files.writeText(link, 'draft'))).toBe(link)
    expect(lstatSync(link).isSymbolicLink()).toBe(true)
    expect(readFileSync(path, 'utf8')).toBe('draft')
  })

  test('a full disk during growth leaves the old text, a partial rewrite keeps a private recovery copy', async () => {
    const folder = join(root, 'save')
    mkdirSync(folder)
    const path = join(folder, 'notes')
    const original = 'first draft'
    writeFileSync(path, original)
    const file = await open(path, 'r')
    const target = (await file.stat()).ino
    const prototype: {
      write(data: Buffer, offset: number, length: number, position: number): Promise<{ bytesWritten: number }>
    } = Object.getPrototypeOf(file)
    await file.close()
    // Fail just the target after two bytes. The staged sibling is written normally.
    const writes = spyOn(prototype, 'write').mockImplementation(async function (
      this: FileHandle,
      bytes: Buffer,
      offset: number,
      length: number,
      position: number,
    ) {
      if (fstatSync(this.fd).ino === target) {
        writeSync(this.fd, bytes, offset, Math.min(2, length), position)
        throw Object.assign(new Error('disk full'), { code: 'ENOSPC' })
      }
      return { bytesWritten: writeSync(this.fd, bytes, offset, length, position), buffer: bytes }
    })
    try {
      expect(kind(await files.writeText(path, 'longer replacement', original))).toBe('failed')
      expect(readFileSync(path, 'utf8')).toBe(original)
      expect(readdirSync(folder)).toEqual(['notes'])
      const failure = await files.writeText(path, 'short', original)
      const copy = readdirSync(folder).find(name => name.endsWith('.tmp'))
      if (failure.ok || !copy) throw new Error('Missing recovery file after partial write')
      const recovery = join(folder, copy)
      expect(failure.error.message).toContain(recovery)
      expect(readFileSync(recovery, 'utf8')).toBe('short')
      if (process.platform !== 'win32') expect(lstatSync(recovery).mode & 0o077).toBe(0)

      // Desktop keeps these copies in its own state, outside the Git checkout.
      const recoveryDir = join(dir, 'recovery')
      const launch = () =>
        new FileOps({ home: dir, recoveryDir, dataUrlMaxMb: () => 16, trash: async () => {} })
      const failed = await launch().writeText(path, 'saved', undefined, 'default')
      expect(kind(failed)).toBe('failed')
      expect(readdirSync(folder).toSorted()).toEqual([copy, 'notes'].toSorted())
      const restarted = launch()
      const read = async (profile = 'default') => value(await restarted.readText(path, profile)).recovery
      expect(value(await restarted.readText(path)).recovery).toBeUndefined()
      expect(await read('work')).toBeUndefined()
      const saved = await read()
      expect(saved?.text).toBe('saved')
      if (!saved) throw new Error('Missing recovery after restart')
      expect(dirname(dirname(saved.path))).toBe(dir)
      const otherProfile = await launch().writeText(path, 'other', undefined, 'work')
      expect(kind(otherProfile)).toBe('failed')
      const workCopy = await read('work')
      if (!workCopy) throw new Error('Missing other profile copy')
      expect(workCopy.text).toBe('other')
      expect(dirname(workCopy.path)).not.toBe(dirname(saved.path))
      if (process.platform !== 'win32') {
        expect(lstatSync(dirname(saved.path)).mode & 0o077).toBe(0)
        chmodSync(saved.path, 0o644)
        expect(await read()).toBeUndefined()
        chmodSync(saved.path, 0o600)
      }
      writeFileSync(saved.path, 'save')
      expect(await read()).toBeUndefined()
      writeFileSync(saved.path, 'saved')
      const alternate = join(dir, 'other')
      renameSync(saved.path, alternate)
      symlinkSync(alternate, saved.path)
      expect(await read()).toBeUndefined()
      unlinkSync(saved.path)
      renameSync(alternate, saved.path)
      expect((await read())?.text).toBe('saved')
      renameSync(path, path + '.first')
      writeFileSync(path, original)
      expect(await read()).toBeUndefined()
      renameSync(path + '.first', path)
      writes.mockRestore()
      expect(kind(await restarted.writeText(path, 'saved', 'stale', 'default'))).toBe('changed')
      expect(readFileSync(saved.path, 'utf8')).toBe('saved')
      expect(value(await restarted.writeText(path, 'different', undefined, 'default'))).toBe(path)
      expect(readFileSync(saved.path, 'utf8')).toBe('saved')
      expect(value(await restarted.writeText(path, 'saved', 'different', 'default'))).toBe(path)
      expect(existsSync(saved.path)).toBe(false)
      expect(readFileSync(workCopy.path, 'utf8')).toBe('other')
      expect(readFileSync(recovery, 'utf8')).toBe('short')
    } finally {
      writes.mockRestore()
    }
  })

  test('writing text: new files, in place for existing ones, through a symlink keeping it', async () => {
    expect(value(await files.writeText(join(root, 'IDEA.md'), 'idea'))).toBe(join(root, 'IDEA.md'))
    expect(readFileSync(join(root, 'IDEA.md'), 'utf8')).toBe('idea')
    value(await files.writeText(join(root, 'readme-link'), '# changed\n'))
    expect(readlinkSync(join(root, 'readme-link'))).toBe(join(root, 'README.md'))
    expect(readFileSync(join(root, 'README.md'), 'utf8')).toBe('# changed\n')
    expect(kind(await files.writeText(join(root, 'no-folder', 'x.md'), 'x'))).toBe('missing')
    // Through a symlink to a folder, the write lands where the link points.
    value(await files.writeText(join(root, 'escape', 'note.txt'), 'n'))
    expect(readFileSync(join(outside, 'note.txt'), 'utf8')).toBe('n')
    unlinkSync(join(outside, 'note.txt'))
  })

  test('rename in place, never over an existing entry; trash the entry itself', async () => {
    writeFileSync(join(root, 'IDEA.md'), 'idea')
    expect(value(await files.rename(join(root, 'IDEA.md'), 'PLAN.md'))).toBe(join(root, 'PLAN.md'))
    expect(kind(await files.rename(join(root, 'PLAN.md'), 'README.md'))).toBe('exists')
    // A symlink is renamed and trashed itself, never what it points at.
    expect(value(await files.rename(join(root, 'escape'), 'escape-2'))).toBe(join(root, 'escape-2'))
    expect(value(await files.trash(join(root, 'escape-2')))).toBeNull()
    expect(trashed).toEqual([join(root, 'escape-2')])
    expect(lstatSync(join(outside, 'secret.txt')).isFile()).toBe(true)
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
    home: dir,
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

  test("a window's watches end with it; a missing path is refused", async () => {
    const id = value(await watches.start(3, join(root, 'README.md')))
    const size = watches.size
    watches.forgetWindow(3)
    expect(watches.size).toBe(size - 1)
    writeFileSync(join(root, 'README.md'), 'after\n')
    await Bun.sleep(300)
    expect(seen(id)).toEqual([])
    expect(kind(await watches.start(1, join(root, 'nothing')))).toBe('missing')
    watches.closeAll()
    expect(watches.size).toBe(0)
  })
})

test('a late peer check cannot rename or trash a replacement entry', async () => {
  const folder = join(dir, 'late')
  mkdirSync(folder)
  const source = join(folder, 'draft.txt')
  const target = join(folder, 'saved.txt')
  writeFileSync(source, 'old')
  const rename = await files.rename(source, 'saved.txt', async (...paths) => {
    expect(paths).toEqual([source, target])
    renameSync(source, join(folder, 'original.txt'))
    writeFileSync(source, 'replacement')
  })
  expect(kind(rename)).toBe('changed')
  expect(readFileSync(source, 'utf8')).toBe('replacement')
  expect(existsSync(target)).toBe(false)
  const trash = await files.trash(source, async (...paths) => {
    expect(paths).toEqual([source])
    renameSync(source, target)
    writeFileSync(source, 'new work')
  })
  expect(kind(trash)).toBe('changed')
  expect(readFileSync(source, 'utf8')).toBe('new work')
  expect(readFileSync(target, 'utf8')).toBe('replacement')
  expect(readFileSync(join(folder, 'original.txt'), 'utf8')).toBe('old')
})

test('while one window moves a folder, no other window can replace it, edit through it or claim its name', async () => {
  const source = join(dir, 'active')
  const target = join(dir, 'next')
  const peer = join(dir, 'peer')
  mkdirSync(source)
  mkdirSync(peer)
  writeFileSync(join(source, 'draft.txt'), 'initial')
  const accepted = Promise.withResolvers<void>()
  const done = Promise.withResolvers<void>()
  const first = files.rename(source, 'next', () => {
    accepted.resolve()
    return done.promise
  })
  await accepted.promise
  try {
    expect(kind(await files.rename(peer, 'next'))).toBe('changed')
    expect(kind(await files.trash(join(source, 'draft.txt')))).toBe('changed')
    expect(kind(await files.writeText(join(source, 'draft.txt'), 'later', 'initial'))).toBe('changed')
    expect(kind(await files.writeText(join(peer, 'draft.txt'), 'unrelated'))).toBe('ok')
  } finally {
    done.resolve()
  }
  expect(value(await first)).toBe(target)
  expect(readFileSync(join(target, 'draft.txt'), 'utf8')).toBe('initial')
  expect(readFileSync(join(peer, 'draft.txt'), 'utf8')).toBe('unrelated')
  expect(kind(await files.rename(target, 'active'))).toBe('ok')
})

test('simultaneous renames to one destination preserve both files', async () => {
  const left = join(dir, 'left.txt')
  const right = join(dir, 'right.txt')
  writeFileSync(left, 'left')
  writeFileSync(right, 'right')
  const target = 'shared.txt'
  const results = await Promise.all([files.rename(left, target), files.rename(right, target)])
  expect(results.filter(result => result.ok)).toHaveLength(1)
  const contents = [left, right, join(dir, target)].filter(existsSync).map(path => readFileSync(path, 'utf8'))
  expect(contents.toSorted()).toEqual(['left', 'right'])
})
