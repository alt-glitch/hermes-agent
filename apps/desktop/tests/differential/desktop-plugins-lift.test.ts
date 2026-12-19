/**
 * Per-profile desktop plugins moved into the app's folder at start (`main/desktop-plugins-lift.ts`)
 * against `main`'s own migrateProfileScopedDesktopPlugins (electron/desktop-plugins-root.ts, with
 * main's run-elsewhere marker reader from profile-runs-elsewhere.ts as its "sandboxed" test), over
 * generated homes: profiles holding plugin folders (some already at the root, some files instead
 * of folders), profiles a plugin runs elsewhere, and a marker folder that is a file. Afterwards
 * the two homes hold the same tree. Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { liftProfileDesktopPlugins } from '../../main/desktop-plugins-lift.ts'
import { scratch } from '../integration/fixtures/workspace.ts'

const MAIN = process.env['HERMES_MAIN']

interface MainLift {
  migrateProfileScopedDesktopPlugins: (
    home: string,
    root: string,
    isLaunched: (p: string) => boolean,
  ) => Promise<string[]>
}
interface MainMarkers {
  readRunElsewhereMarker: (home: string, profile: string) => unknown
}

const dir = scratch('desktop-plugins-lift-diff')
afterAll(() => rmSync(dir, { recursive: true, force: true }))
let n = 0

const plugin = fc.constantFrom('notes', 'clock', 'theme-x', 'pets')
const profile = fc.record({
  name: fc.constantFrom('work', 'Play', 'sbx', 'empty'),
  plugins: fc.uniqueArray(plugin, { maxLength: 3 }),
  stray: fc.boolean(),
  marked: fc.boolean(),
})
const home = fc.record({
  profiles: fc.uniqueArray(profile, { maxLength: 3, selector: p => p.name }),
  atRoot: fc.uniqueArray(plugin, { maxLength: 2 }),
  markerFolderIsAFile: fc.boolean(),
})

/** Writes the generated home under `at`. */
function build(at: string, h: typeof home extends fc.Arbitrary<infer T> ? T : never): void {
  mkdirSync(join(at, 'desktop-plugins'), { recursive: true })
  for (const id of h.atRoot) {
    mkdirSync(join(at, 'desktop-plugins', id))
    writeFileSync(join(at, 'desktop-plugins', id, 'plugin.js'), `// root ${id}\n`)
  }
  if (h.markerFolderIsAFile) writeFileSync(join(at, 'profiles_run_elsewhere'), 'not a folder')
  for (const p of h.profiles) {
    const scoped = join(at, 'profiles', p.name, 'desktop-plugins')
    mkdirSync(scoped, { recursive: true })
    for (const id of p.plugins) {
      mkdirSync(join(scoped, id))
      writeFileSync(join(scoped, id, 'plugin.js'), `// ${p.name} ${id}\n`)
    }
    if (p.stray) writeFileSync(join(scoped, 'README.txt'), 'a file, not a plugin\n')
    if (p.marked && !h.markerFolderIsAFile) {
      mkdirSync(join(at, 'profiles_run_elsewhere'), { recursive: true })
      writeFileSync(join(at, 'profiles_run_elsewhere', `${p.name.toLowerCase()}.json`), '{"plugin": "box"}')
    }
  }
}

/** Every path under `root`, relative, folders marked with a trailing slash. */
function tree(root: string): string[] {
  const out: string[] = []
  const walk = (at: string): void => {
    for (const name of readdirSync(at).toSorted()) {
      const path = join(at, name)
      const folder = statSync(path).isDirectory()
      out.push(relative(root, path) + (folder ? '/' : ''))
      if (folder) walk(path)
    }
  }
  walk(root)
  return out
}

test.skipIf(MAIN === undefined)(
  'per-profile desktop plugins land where main lands them',
  async () => {
    const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/desktop-plugins-root.ts'))) as MainLift
    const markers = (await import(
      join(MAIN ?? '', 'apps/desktop/electron/profile-runs-elsewhere.ts')
    )) as MainMarkers
    await fc.assert(
      fc.asyncProperty(home, async h => {
        n += 1
        const ours = join(dir, `ours-${n}`)
        const theirs = join(dir, `theirs-${n}`)
        build(ours, h)
        build(theirs, h)
        const mine = await liftProfileDesktopPlugins(ours, join(ours, 'desktop-plugins'))
        const reference = await main.migrateProfileScopedDesktopPlugins(
          theirs,
          join(theirs, 'desktop-plugins'),
          p => markers.readRunElsewhereMarker(theirs, p) !== null,
        )
        expect(tree(ours)).toEqual(tree(theirs))
        expect(mine.map(path => relative(ours, path)).toSorted()).toEqual(
          reference.map(path => relative(theirs, path)).toSorted(),
        )
      }),
      { numRuns: 300 },
    )
  },
  60_000,
)
