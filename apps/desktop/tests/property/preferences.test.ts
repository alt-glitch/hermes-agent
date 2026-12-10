/**
 * T18 (concurrent read-modify-write drops another writer's change), on `ui-preferences.json`.
 *
 * Several writers, each with its own `Preferences` over one real file and its own possibly stale
 * view, run generated edits concurrently. Every step of a write awaits the filesystem, so writers
 * interleave the way processes do and only the lock keeps them apart. Afterwards:
 * - nothing acknowledged is lost: each key holds the value of the last write (by revision) that
 *   applied to it;
 * - no edit made on a stale view lands: a write that names a `base` applies only when the stored
 *   value right before it was that base, otherwise it reports a conflict;
 * - revisions are gapless, one per write that changed the file.
 * The counterexample from `notes/bugclasses/desktop-tui-state.md` (a stale window's keybind list
 * written over a newer one) is the first `examples` entry.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import type { PreferencesSnapshot } from '@hermes/desktop-ipc'
import { Preferences } from '../../main/preferences.ts'
import type { Change } from '../../main/preferences.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'prefs-prop-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))

const KEYS = ['hermes.desktop.keybinds', 'hermes.desktop.theme', 'hermes-desktop-a', 'hermes-desktop-b']

interface Op {
  readonly key: string
  readonly value: string | null
  /** Name the value this writer last saw as the base (compare-and-set). */
  readonly cas: boolean
  /** Read the store again before this edit (a fresh view) or keep the old one. */
  readonly refresh: boolean
}

const op: fc.Arbitrary<Op> = fc.record({
  key: fc.constantFrom(...KEYS),
  value: fc.option(fc.constantFrom('["mod+k"]', '["mod+k","mod+p"]', '["mod+k","mod+shift+k"]', 'dark'), {
    nil: null,
  }),
  cas: fc.boolean(),
  refresh: fc.boolean(),
})

interface Applied {
  readonly revision: number
  readonly change: Change
  /** False for a change that left the store as it was (deleting what was gone). */
  readonly changed: boolean
}

let run = 0

async function writer(
  path: string,
  id: number,
  ops: readonly Op[],
  log: Applied[],
  snapshots: Map<number, PreferencesSnapshot>,
): Promise<void> {
  const store = new Preferences(path)
  let view = await store.read()
  for (const [index, { key, value: picked, cas, refresh }] of ops.entries()) {
    // Every value written is unique, so a write that applies always makes a new revision.
    const value = picked === null ? null : `${picked}#${id}.${index}`
    // oxlint-disable-next-line no-await-in-loop -- a writer edits one step at a time
    if (refresh) view = await store.read()
    const change: Change = cas ? { key, value, base: view.values[key] ?? null } : { key, value }
    // oxlint-disable-next-line no-await-in-loop
    const written = await store.write([change])
    snapshots.set(written.snapshot.revision, written.snapshot)
    if (!written.conflicts.includes(key)) {
      log.push({ revision: written.snapshot.revision, change, changed: written.changed })
    }
    view = written.snapshot
  }
}

test('T18: concurrent writers lose nothing and a stale view never overwrites', async () => {
  await fc.assert(
    fc.asyncProperty(
      fc.array(fc.array(op, { minLength: 1, maxLength: 6 }), { minLength: 2, maxLength: 4 }),
      async scripts => {
        const home = join(root, `run-${(run += 1)}`)
        mkdirSync(home)
        const log: Applied[] = []
        const snapshots = new Map<number, PreferencesSnapshot>([
          [0, { generation: '', revision: 0, values: {} }],
        ])
        await Promise.all(scripts.map((ops, id) => writer(home, id, ops, log, snapshots)))

        const stored = JSON.parse(
          readFileSync(join(home, 'ui-preferences.json'), 'utf8'),
        ) as PreferencesSnapshot
        const top = Math.max(...snapshots.keys())
        // Gapless: every revision up to the last one was produced by some acknowledged write.
        for (let revision = 0; revision <= top; revision += 1) expect(snapshots.has(revision)).toBe(true)
        expect(stored.revision).toBe(top)

        for (const key of KEYS) {
          const last = log
            .filter(entry => entry.change.key === key)
            .toSorted((a, b) => a.revision - b.revision)
            .at(-1)
          expect(stored.values[key] ?? null).toBe(last === undefined ? null : last.change.value)
        }
        for (const { revision, change, changed } of log) {
          if (change.base === undefined) continue
          // The value right before it: the previous revision's when it made one, else its own.
          const before = snapshots.get(changed ? revision - 1 : revision)?.values[change.key] ?? null
          expect(before).toBe(change.base)
        }
      },
    ),
    {
      numRuns: 60,
      examples: [
        [
          [
            [{ key: 'hermes.desktop.keybinds', value: '["mod+k","mod+p"]', cas: true, refresh: true }],
            [
              { key: 'hermes.desktop.theme', value: 'dark', cas: false, refresh: true },
              { key: 'hermes.desktop.keybinds', value: '["mod+k","mod+shift+k"]', cas: true, refresh: false },
            ],
          ],
        ],
      ],
    },
  )
}, 120_000)
