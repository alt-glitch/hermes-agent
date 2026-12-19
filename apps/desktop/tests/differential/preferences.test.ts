/**
 * The machine's UI preferences store (`main/preferences.ts`) against `main`'s own writer
 * (electron/ui-preferences.ts `writeUiPreferences`, with its 3-way rebase from
 * apps/shared/src/ui-preferences-merge.ts), over generated sequences of writes from a store that
 * is missing, unreadable or one `main` wrote: after every write the same values, the same
 * revision, the same answer (stored, unchanged or refused) and the same file on disk or none.
 *
 * Left out on purpose: `expected` (a refusal this build adds for the review dialog; never sent
 * here), a delete that names a base (rebased here, so items another window added to a list stay;
 * main deletes outright: its renderer never sends one, and this build's plugin consent relies on
 * it, tests/integration/preferences.test.ts), the generation's random value (only whether it was kept), the file's layout and the
 * unknown top-level fields this build keeps (main drops them).
 * Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { Preferences, PREFERENCES_FILE } from '../../main/preferences.ts'
import { scratch } from '../integration/fixtures/workspace.ts'

const MAIN = process.env['HERMES_MAIN']

interface Write {
  readonly values: Record<string, string | null>
  readonly bases?: Record<string, string | null>
  readonly seed: boolean
}
interface Snapshot {
  readonly generation?: string
  readonly revision: number
  readonly values: Record<string, string>
}
type MainWrite = (file: string, write: Write) => Promise<Snapshot>

const dir = scratch('preferences-diff')
afterAll(() => rmSync(dir, { recursive: true, force: true }))
let n = 0

const keys = fc.constantFrom(
  'hermes.desktop.theme',
  'hermes.desktop.favorites',
  'hermes-desktop-layout',
  'hermes-onboarding-done',
)
const json = fc.oneof(
  fc.array(fc.constantFrom('a', 'b', 'c', 'd'), { maxLength: 4 }).map(list => JSON.stringify(list)),
  fc
    .dictionary(fc.constantFrom('x', 'y', 'z'), fc.constantFrom(1, 2, 'q'), { maxKeys: 3 })
    .map(record => JSON.stringify(record)),
)
const value = fc.oneof(fc.constant(null), fc.constantFrom('dark', 'light', '', 'true'), json)
const write = fc.record({
  values: fc.dictionary(keys, value, { minKeys: 0, maxKeys: 3 }),
  bases: fc.option(fc.dictionary(keys, value, { maxKeys: 3 }), { nil: undefined }),
  seed: fc.boolean(),
})
const start = fc.constantFrom('missing', 'corrupt', 'main', 'empty-values')

const seedFile = (file: string, kind: string): void => {
  if (kind === 'missing') return
  if (kind === 'corrupt') return writeFileSync(file, '{"version": 1, "values": {')
  const values =
    kind === 'main' ? { 'hermes.desktop.theme': 'dark', 'hermes.desktop.favorites': '["a","b"]' } : {}
  writeFileSync(file, JSON.stringify({ version: 1, generation: 'g0', revision: 7, values }))
}

const stored = (text: string): Snapshot | 'unreadable' => {
  try {
    return JSON.parse(text) as Snapshot
  } catch {
    return 'unreadable'
  }
}

/** What a caller can observe after one write. */
const outcome = (
  file: string,
  answer: { ok: true; snapshot: Snapshot; changed: boolean } | { ok: false },
) => {
  const disk = existsSync(file) ? stored(readFileSync(file, 'utf8')) : null
  return {
    answer: answer.ok
      ? { revision: answer.snapshot.revision, values: answer.snapshot.values, changed: answer.changed }
      : 'refused',
    disk:
      disk === null || disk === 'unreadable'
        ? disk
        : { revision: disk.revision, values: disk.values, keptGeneration: disk.generation === 'g0' },
  }
}

test.skipIf(MAIN === undefined)(
  'every write leaves the store main’s writer leaves',
  async () => {
    const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/ui-preferences.ts'))) as {
      writeUiPreferences: MainWrite
    }
    await fc.assert(
      fc.asyncProperty(start, fc.array(write, { minLength: 1, maxLength: 6 }), async (kind, writes) => {
        n += 1
        const ours = join(dir, `ours-${n}`)
        const theirs = join(dir, `theirs-${n}`)
        mkdirSync(ours)
        mkdirSync(theirs)
        const ourFile = join(ours, PREFERENCES_FILE)
        const theirFile = join(theirs, PREFERENCES_FILE)
        seedFile(ourFile, kind)
        seedFile(theirFile, kind)
        const preferences = new Preferences(ours)
        for (const { values, bases, seed } of writes) {
          const changes = Object.entries(values).map(([key, wanted]) =>
            // main never rebases a delete (its null deletes outright), so a delete carries no base.
            wanted !== null && bases !== undefined && Object.hasOwn(bases, key)
              ? { key, value: wanted, base: bases[key] ?? null }
              : { key, value: wanted },
          )
          // oxlint-disable-next-line no-await-in-loop -- each write sees the one before it
          const mine = await preferences.write(changes, seed).then(
            written => ({ ok: true as const, ...written }),
            () => ({ ok: false as const }),
          )
          const before = existsSync(theirFile) ? readFileSync(theirFile, 'utf8') : null
          // oxlint-disable-next-line no-await-in-loop -- as above
          const reference = await main
            .writeUiPreferences(theirFile, { values, ...(bases === undefined ? {} : { bases }), seed })
            .then(
              snapshot => {
                const after = existsSync(theirFile) ? readFileSync(theirFile, 'utf8') : null
                return { ok: true as const, snapshot, changed: after !== before }
              },
              () => ({ ok: false as const }),
            )
          expect(outcome(ourFile, mine)).toEqual(outcome(theirFile, reference))
        }
      }),
      { numRuns: 300 },
    )
  },
  60_000,
)

/** 1500 items of 100 characters: about 150 kB of JSON, under the 256 kB one value may hold. */
const items = (prefix: string): string[] =>
  Array.from({ length: 1500 }, (_, i) => `${prefix}${i}`.padEnd(100, '.'))

test.skipIf(MAIN === undefined)(
  'a rebased value larger than one write may set is refused, as main refuses it',
  async () => {
    const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/ui-preferences.ts'))) as {
      writeUiPreferences: MainWrite
    }
    const key = 'hermes.desktop.favorites'
    const theirsList = JSON.stringify(items('t'))
    const mineList = JSON.stringify(items('m'))
    for (const side of ['ours', 'theirs']) mkdirSync(join(dir, `big-${side}`))
    const ourFile = join(dir, 'big-ours', PREFERENCES_FILE)
    const theirFile = join(dir, 'big-theirs', PREFERENCES_FILE)
    const preferences = new Preferences(join(dir, 'big-ours'))
    await preferences.write([{ key, value: theirsList }])
    await main.writeUiPreferences(theirFile, { values: { [key]: theirsList }, seed: false })
    // Each list alone fits; rebased onto the other window's list, the two together do not.
    const mine = await preferences.write([{ key, value: mineList, base: '[]' }]).then(
      () => 'stored',
      () => 'refused',
    )
    const reference = await main
      .writeUiPreferences(theirFile, { values: { [key]: mineList }, bases: { [key]: '[]' }, seed: false })
      .then(
        () => 'stored',
        () => 'refused',
      )
    expect([mine, reference]).toEqual(['refused', 'refused'])
    expect(readFileSync(ourFile, 'utf8')).toContain('t1499')
  },
)
