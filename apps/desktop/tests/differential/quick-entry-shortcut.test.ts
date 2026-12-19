/**
 * Quick Entry's chord (`main/windows/chords.ts` `parseAccelerator`, and `quick-entry.json` read by
 * `main/windows/saved.ts` `decodeQuickEntry`) against `main`'s own parseQuickEntryShortcut and
 * sanitizeQuickEntrySettings (electron/quick-entry.ts), over generated chords made of modifier
 * names, key names, letters, digits, punctuation and stray text in any case and spacing: the same
 * accelerator or the same refusal, and the same settings from the same file.
 * Skipped unless HERMES_MAIN points at a `main` checkout.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { join } from 'node:path'
import { parseAccelerator } from '../../main/windows/chords.ts'
import { decodeQuickEntry } from '../../main/windows/saved.ts'

const MAIN = process.env['HERMES_MAIN']

interface MainQuickEntry {
  parseQuickEntryShortcut: (raw: unknown) => ReturnType<typeof parseAccelerator>
  sanitizeQuickEntrySettings: (raw: unknown) => { enabled: boolean; shortcut: string }
}

const token = fc.oneof(
  fc.constantFrom(
    'CommandOrControl',
    'CmdOrCtrl',
    'Command',
    'Cmd',
    'Control',
    'Ctrl',
    'Alt',
    'Option',
    'AltGr',
    'Shift',
    'Super',
    'Meta',
    'Space',
    'Escape',
    'Esc',
    'Enter',
    'Return',
    'Tab',
    'Plus',
    'Up',
    'F1',
    'F12',
    'F24',
    'F25',
    'num5',
    'numadd',
    'PrintScreen',
    'MediaPlayPause',
  ),
  fc.constantFrom('a', 'Z', '7', '/', '`', ',', '~', '+', ' ', '', 'ab', 'é'),
)
const chord = fc
  .tuple(
    fc.array(token, { maxLength: 4 }),
    fc.constantFrom('+', ' + ', '+ '),
    fc.constantFrom('lower', 'upper', 'as is'),
  )
  .map(([parts, joiner, kase]) => {
    const text = parts.join(joiner)
    return kase === 'lower' ? text.toLowerCase() : kase === 'upper' ? text.toUpperCase() : text
  })

test.skipIf(MAIN === undefined)('a typed chord parses to main’s accelerator or main’s refusal', async () => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/quick-entry.ts'))) as MainQuickEntry
  fc.assert(
    fc.property(chord, raw => {
      expect(parseAccelerator(raw)).toEqual(main.parseQuickEntryShortcut(raw))
    }),
    { numRuns: 3000 },
  )
})

test.skipIf(MAIN === undefined)('a saved quick-entry.json gives main’s settings', async () => {
  const main = (await import(join(MAIN ?? '', 'apps/desktop/electron/quick-entry.ts'))) as MainQuickEntry
  const record = fc.record(
    {
      enabled: fc.oneof(fc.boolean(), fc.constantFrom('true', 0, null)),
      shortcut: fc.oneof(chord, fc.constantFrom(42, null)),
    },
    { requiredKeys: [] },
  )
  fc.assert(
    fc.property(record, raw => {
      expect(decodeQuickEntry(raw)).toEqual(main.sanitizeQuickEntrySettings(raw))
    }),
    { numRuns: 2000 },
  )
})
