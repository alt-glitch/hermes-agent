/**
 * T22 (notes/bugclasses/desktop-tui-state.md: path validation by string prefix, where a check
 * runs on the raw string and the filesystem resolves it differently later): generated paths
 * made of `..`, `.`, symlinks that point inside, outside and at a sibling, empty segments, and
 * a sibling folder whose name starts with the granted folder's (`/work` vs `/work-other`), on a
 * real tree.
 *
 * Asserted: whatever `Workspaces.inside` accepts, the path it returns (the one every operation
 * then uses) resolves on disk (`realpath -m`, GNU coreutils, an oracle that is not our code) to
 * the granted folder or below it; and a path under the granted folder through real folders
 * only is accepted. `entry` (rename, trash) never names the granted folder itself.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import fc from 'fast-check'
import { JsonFile } from '../../main/json-file.ts'
import { grantsCodec, Outside, Workspaces } from '../../main/workspace/grants.ts'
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
const grantsFile = join(base, 'grants.json')
writeFileSync(grantsFile, JSON.stringify({ roots: [root] }))

const grants = new Workspaces({
  saved: new JsonFile(grantsFile, grantsCodec),
  projectDirFile: join(base, 'project-dir.json'),
  home: base,
})

/** Where the filesystem puts `path`: every symlink followed, `..` taken after it. */
function onDisk(path: string): string {
  const result = spawnSync('realpath', ['-m', '--', path], { encoding: 'utf8' })
  if (result.status !== 0) throw new Error(result.stderr)
  return result.stdout.trim()
}

const under = (folder: string, path: string): boolean => {
  const rel = relative(folder, path)
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !rel.startsWith(sep))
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

const accepted = async (path: string) => {
  try {
    return await grants.inside(path)
  } catch (error) {
    if (error instanceof Outside) return null
    throw error
  }
}

describe('T22: a granted folder holds every path it lets through', () => {
  test('generated paths: what is accepted lands inside on disk', async () => {
    await fc.assert(
      fc.asyncProperty(paths, async path => {
        const inside = await accepted(path)
        if (inside !== null) expect(under(root, onDisk(inside.path))).toBe(true)
      }),
      {
        numRuns: 400,
        examples: [
          // The string-prefix counterexample: a sibling named like the granted folder.
          [`${root}-other/secret.txt`],
          // A symlink inside the folder that points out of it.
          [`${root}/out-link/secret.txt`],
          [`${root}/sib-link/secret.txt`],
          [`${root}/sub/file-link`],
          [`${root}/sub/../../outside/secret.txt`],
        ],
      },
    )
  })

  test('generated paths through real folders only are accepted', async () => {
    const plain = fc
      .array(fc.constantFrom('sub', 'deep', 'x', 'notes.md', '.'), { maxLength: 5 })
      .map(segments => [root, ...segments].join('/'))
    await fc.assert(
      fc.asyncProperty(plain, async path => {
        expect(await accepted(path)).not.toBeNull()
      }),
      { numRuns: 100 },
    )
  })

  test('rename and trash never name the granted folder, nor reach through a symlink', async () => {
    await fc.assert(
      fc.asyncProperty(paths, async path => {
        let entry
        try {
          entry = await grants.entry(path)
        } catch (error) {
          if (error instanceof Outside) return
          throw error
        }
        expect(entry.path).not.toBe(root)
        // The entry's folder is resolved; the entry itself (perhaps a symlink) is what is touched.
        expect(under(root, onDisk(join(entry.path, '..')))).toBe(true)
        expect(under(root, entry.path)).toBe(true)
      }),
      { numRuns: 300, examples: [[root], [`${root}/.`], [`${root}/sub/..`], [`${root}/in-link/..`]] },
    )
  })
})
