/**
 * T18 (concurrent read-modify-write drops another writer's change), on `ui-preferences.json`.
 *
 * Several writers, each with its own `Preferences` over one real file and its own possibly stale
 * view, run generated edits concurrently. (The lock itself, between processes, is the subject of
 * `connections-store.test.ts`, which shares `main/shared-file.ts`.) Afterwards:
 * - nothing acknowledged is lost: each key holds what the last write (by revision) stored;
 * - an edit made on a stale view is rebased, never written over: a write that names a `base`
 *   stores `rebase(base, value right before it, its value)`, and every list item another writer
 *   added since that base is still there unless this write removed it too;
 * - revisions are gapless, one per write that changed the file.
 * The counterexample from `notes/bugclasses/desktop-tui-state.md` (a stale window's keybind list
 * written over a newer one) is the first `examples` entry. A second property checks the rebase
 * on its own: what either side added stays, what either side removed goes.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import type { PreferencesSnapshot } from '@hermes/desktop-ipc'
import { Preferences } from '../../main/preferences.ts'
import type { Change } from '../../main/preferences.ts'
import { rebase } from '../../main/preferences-merge.ts'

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
    // Lists get an item of their own and scalars a suffix, so every write is told apart.
    const value =
      picked === null
        ? null
        : picked.startsWith('[')
          ? JSON.stringify([...(JSON.parse(picked) as string[]), `w${id}.${index}`])
          : `${picked}#${id}.${index}`
    // oxlint-disable-next-line no-await-in-loop -- a writer edits one step at a time
    if (refresh) view = await store.read()
    const change: Change = cas ? { key, value, base: view.values[key] ?? null } : { key, value }
    // oxlint-disable-next-line no-await-in-loop
    const written = await store.write([change])
    snapshots.set(written.snapshot.revision, written.snapshot)
    log.push({ revision: written.snapshot.revision, change, changed: written.changed })
    view = written.snapshot
  }
}

test('T18: concurrent writers lose nothing and a stale view is rebased, not written over', async () => {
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

        const at = (revision: number, key: string): string | null =>
          snapshots.get(revision)?.values[key] ?? null
        for (const key of KEYS) {
          const last = log
            .filter(entry => entry.change.key === key && entry.changed)
            .toSorted((a, b) => a.revision - b.revision)
            .at(-1)
          expect(stored.values[key] ?? null).toBe(last === undefined ? null : at(last.revision, key))
        }
        for (const { revision, change, changed } of log) {
          if (!changed) continue
          const before = at(revision - 1, change.key)
          const expected =
            change.base === undefined ? change.value : rebase(change.base, before, change.value)
          expect(at(revision, change.key)).toBe(expected)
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

const items = fc.uniqueArray(fc.constantFrom('a', 'b', 'c', 'd', 'e'), { maxLength: 5 })

test('T18: a rebased list keeps what either side added and drops what either side removed', () => {
  fc.assert(
    fc.property(items, items, items, (base, theirs, mine) => {
      const merged = JSON.parse(
        rebase(JSON.stringify(base), JSON.stringify(theirs), JSON.stringify(mine)) ?? '[]',
      ) as string[]
      const added = [...theirs, ...mine].filter(item => !base.includes(item))
      const removed = base.filter(item => !theirs.includes(item) || !mine.includes(item))
      for (const item of added) expect(merged).toContain(item)
      for (const item of removed) expect(merged).not.toContain(item)
      expect(new Set(merged).size).toBe(merged.length)
    }),
    { numRuns: 2000, examples: [[['a'], ['a', 'b'], ['a', 'c']]] },
  )
})

test('T18: a rebased record keeps the fields only the other side changed', () => {
  const record = fc.dictionary(fc.constantFrom('x', 'y', 'z'), fc.constantFrom('1', '2', '3'))
  fc.assert(
    fc.property(record, record, record, (base, theirs, mine) => {
      const merged = JSON.parse(
        rebase(JSON.stringify(base), JSON.stringify(theirs), JSON.stringify(mine)) ?? '{}',
      ) as Record<string, string>
      for (const field of new Set([...Object.keys(base), ...Object.keys(theirs), ...Object.keys(mine)])) {
        const changedByMine = base[field] !== mine[field]
        expect(merged[field]).toBe(changedByMine ? mine[field] : theirs[field])
      }
    }),
    {
      numRuns: 2000,
      examples: [
        [{ firstTimeSplash: '1' }, { firstTimeSplash: '1', renameSplash: '2' }, { firstTimeSplash: '3' }],
      ],
    },
  )
})
