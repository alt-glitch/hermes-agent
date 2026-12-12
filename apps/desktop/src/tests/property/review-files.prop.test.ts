import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { reviewFile, reviewRows, workingFile } from '../../workspace/review-files'
import { holds } from './support/holds'

const changed = (path: string, added = 1, removed = 0) => ({
  path,
  added,
  removed,
  status: 'M',
  staged: false,
})

test('review tree separates deleted files from folders replacing them and compacts sparse paths', () => {
  const deleted = { ...changed('src', 0, 8), status: 'D' }
  const files = [deleted, changed('src/lib/views/one.ts', 4), changed('src/lib/views/two.ts', 2, 1)]
  const folded = new Set(['src/lib/views/'])
  expect(reviewRows(files, true, folded)).toEqual([
    { kind: 'folder', depth: 0, path: 'src/lib/views/', name: 'src/lib/views', added: 6, removed: 1 },
    { kind: 'file', depth: 0, name: 'src', change: deleted },
  ])
  expect(reviewRows(files, false, folded).map(row => row.name)).toEqual(files.map(file => file.path))
})

test('folded totals equal the visible and hidden changes, preserving paths and the actual file for each action', () => {
  const segment = fc.constantFrom('ab', 'ab1', 'hello world', '📂', 'note.md', 'src', 'x\\y', '0', 'a:1')
  const change = fc.record({
    path: fc.array(segment, { minLength: 1, maxLength: 5 }).map(parts => parts.join('/')),
    added: fc.nat(250),
    removed: fc.nat(250),
    staged: fc.boolean(),
    status: fc.constantFrom('?', 'M', 'D'),
  })
  holds(
    fc.property(fc.uniqueArray(change, { selector: item => item.path, maxLength: 30 }), files => {
      const all = reviewRows(files, true, new Set())
      const folders = all.filter(row => row.kind === 'folder')
      const entries = all.filter(row => row.kind === 'file')
      expect(entries).toHaveLength(files.length)
      for (const file of files)
        expect(entries.find(row => row.change === file)?.name).toBe(file.path.split('/').at(-1))
      for (const item of folders) {
        const contents = files.filter(file => file.path.startsWith(item.path))
        expect(item.added).toBe(contents.reduce((sum, file) => sum + file.added, 0))
        expect(item.removed).toBe(contents.reduce((sum, file) => sum + file.removed, 0))
      }
      const collapsed = reviewRows(files, true, new Set(folders.map(row => row.path)))
      expect(collapsed.every(row => row.depth === 0)).toBe(true)
      expect(
        collapsed.reduce((sum, row) => sum + (row.kind === 'folder' ? row.added : row.change.added), 0),
      ).toBe(files.reduce((sum, file) => sum + file.added, 0))
    }),
    500,
  )
})

test('working copy previews use Git paths inside the checkout on both platforms', () => {
  expect(workingFile('C:\\Repo\\', 'lib/note #2')).toBe('C:\\Repo\\lib\\note #2')
  expect(workingFile('/Repo/', 'lib/file\\name')).toBe('/Repo/lib/file\\name')
  expect(workingFile('/', 'lib/special:thing')).toBe('/lib/special:thing')
  expect(workingFile('C:/Repo', '..\\escape')).toBeNull()
  for (const path of ['', '.', '..', 'doc/../escape', '/etc', './dot', 'a//b']) {
    expect(workingFile('/Repo', path)).toBeNull()
    expect(workingFile('C:/Repo', path)).toBeNull()
  }
})

test('transcript links open only the Git entry for the exact path in this worktree', () => {
  const files = ['note.md', 'dir/note.md', 'nested/dir/note.md'].map(path => changed(path))
  for (const path of ['./dir/note.md', 'dir/note.md', '/repo/nested/dir/note.md']) {
    expect(reviewFile('/repo', '/repo/nested', files, path)).toBe('nested/dir/note.md')
  }
  for (const path of ['/another/repo/nested/dir/note.md', '../note.md', 'note.md', '']) {
    expect(reviewFile('/repo', '/repo/nested', files, path)).toBeNull()
  }
  expect(reviewFile('C:\\Repo', 'c:/repo/nested', files, 'Dir\\NOTE.md')).toBe('nested/dir/note.md')
})
