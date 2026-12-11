/**
 * T22 (notes/bugclasses/desktop-tui-state.md: a path checked as a raw string that the filesystem
 * resolves differently later): generated paths made of `..`, `.`, symlinks that point inside,
 * outside and at a sibling, empty segments, `~`, and a sibling whose name starts with another
 * folder's (`/work` vs `/work-other`), on a real tree.
 *
 * Any folder opens (as in `main`), so nothing is refused; what is kept is that main operates on
 * one canonical string. Asserted: for every path, the path `target` returns (the one every
 * operation then uses) is where the path the user sees (`shown`) lands on disk (`realpath -m`, GNU
 * coreutils, an oracle that is not our code); `entry` (rename, trash) resolves the folder and keeps
 * the entry's own name, so a symlink is renamed or trashed itself, never what it points at.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import fc from 'fast-check'
import { entryPath, resolvePath } from '../../main/workspace/paths.ts'
import { scratch } from '../integration/fixtures/workspace.ts'

const base = realpathSync(scratch('t22'))
afterAll(() => rmSync(base, { recursive: true, force: true }))

const root = join(base, 'work')
mkdirSync(join(root, 'sub', 'deep'), { recursive: true })
mkdirSync(join(base, 'work-other'), { recursive: true })
mkdirSync(join(base, 'outside'), { recursive: true })
writeFileSync(join(base, 'outside', 'secret.txt'), 'secret')
writeFileSync(join(base, 'work-other', 'secret.txt'), 'secret')
writeFileSync(join(root, 'sub', 'notes.md'), 'notes')
symlinkSync(join(root, 'sub'), join(root, 'in-link'))
symlinkSync(join(base, 'outside'), join(root, 'out-link'))
symlinkSync('../work-other', join(root, 'sib-link'))
symlinkSync(join(base, 'outside', 'secret.txt'), join(root, 'sub', 'file-link'))

/** Where the filesystem puts `path`: every symlink followed, `..` taken after it. */
function onDisk(path: string): string {
  const result = spawnSync('realpath', ['-m', '--', path], { encoding: 'utf8' })
  if (result.status !== 0) throw new Error(result.stderr)
  return result.stdout.trim()
}

const SEGMENTS = [
  'sub',
  'deep',
  'in-link',
  'out-link',
  'sib-link',
  'file-link',
  '..',
  '.',
  '',
  'secret.txt',
  'new.txt',
  'notes.md',
]
const starts = [
  root,
  `${root}-other`,
  base,
  join(root, 'sub'),
  `${root}/../work-other`,
  '~/work',
  '~/outside',
]
const paths = fc
  .tuple(fc.constantFrom(...starts), fc.array(fc.constantFrom(...SEGMENTS), { maxLength: 6 }))
  .map(([start, segments]) => [start, ...segments].join('/'))

describe('T22: the path main touches is the path the user sees, resolved once', () => {
  test('generated paths: the operated path is where the shown path lands on disk', async () => {
    await fc.assert(
      fc.asyncProperty(paths, async path => {
        const resolved = await resolvePath(path, base)
        expect(resolved.path).toBe(onDisk(resolved.shown))
      }),
      {
        numRuns: 400,
        examples: [
          [`${root}-other/secret.txt`],
          // Symlinks out of the folder, to a sibling, and to a file: resolved, not taken as written.
          [`${root}/out-link/secret.txt`],
          [`${root}/sib-link/secret.txt`],
          [`${root}/sub/file-link`],
          [`${root}/in-link/new.txt`],
          ['~/work/out-link'],
        ],
      },
    )
  })

  test('rename and trash name the entry itself: its folder resolved, its own name kept', async () => {
    await fc.assert(
      fc.asyncProperty(paths, async path => {
        const named = await entryPath(path, base)
        expect(basename(named.path)).toBe(basename(named.shown))
        expect(dirname(named.path)).toBe(onDisk(dirname(named.shown)))
      }),
      {
        numRuns: 300,
        examples: [[`${root}/out-link`], [`${root}/sub/file-link`], [`${root}/in-link/notes.md`]],
      },
    )
  })
})
