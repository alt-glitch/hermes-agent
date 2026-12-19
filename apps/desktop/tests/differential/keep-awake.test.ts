/**
 * The keep-awake mode an existing `keep-awake.json` gives (`main/settings.ts`) against `main`'s
 * own reader (electron/power-save.ts `readKeepAwakeMode`, which its keep-awake controller applies
 * at start), over generated file contents: no file, unreadable text, the older `{on}` toggle, the
 * `{mode}` shape and stray values. A computer where nobody chose keeps awake while working
 * (main 4bc2efbeb3). Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { Settings } from '../../main/settings.ts'
import { scratch } from '../integration/fixtures/workspace.ts'

const MAIN = process.env['HERMES_MAIN']

const dir = scratch('keep-awake-diff')
afterAll(() => rmSync(dir, { recursive: true, force: true }))
let n = 0

const stray = fc.oneof(
  fc.constantFrom('off', 'while-working', 'always', 'Always', 'on', '', 'never'),
  fc.boolean(),
  fc.constantFrom(0, 1, null),
)
const record = fc.record({ mode: stray, on: stray, offered: fc.boolean() }, { requiredKeys: [] })
/** What is on disk: nothing, text that is not JSON, JSON that is not a record, or a record. */
const file = fc.oneof(
  fc.constant<null>(null),
  fc.constantFrom('{not json', '', 'true', '[]', '"always"'),
  record.map(value => JSON.stringify(value)),
)

test.skipIf(MAIN === undefined)('a saved keep-awake file gives the mode main gives it', async () => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/power-save.ts'))) as {
    readKeepAwakeMode: (persisted: unknown) => string
  }
  fc.assert(
    fc.property(file, text => {
      n += 1
      const userData = join(dir, String(n))
      mkdirSync(userData)
      if (text !== null) writeFileSync(join(userData, 'keep-awake.json'), text)
      // main's controller: JSON.parse of the file, anything unreadable is null.
      let saved: unknown = null
      try {
        saved = text === null ? null : (JSON.parse(text) as unknown)
      } catch {
        saved = null
      }
      const ours: string = new Settings(userData).get().keepAwake
      expect(ours).toBe(main.readKeepAwakeMode(saved))
    }),
    { numRuns: 500 },
  )
})
