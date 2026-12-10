/**
 * Bug class D-CHORD (main's `quick-entry.ts` and `hud-snap-shortcut.ts`): a global chord is a
 * system-wide resource. A feature that re-registers without releasing leaks a chord no setting
 * can free; a quit that does not release keeps another app's chord hostage; a chord saved in one
 * spelling must come back the same, or Settings shows a change the user never made.
 *
 * Here: generated runs of claims (by quick entry and the HUD snap, on chords another program may
 * already hold), releases and quits against a fake of Electron's `globalShortcut`; and generated
 * chord spellings through the parser.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { GlobalChords, parseAccelerator } from '../../main/windows/chords.ts'
import type { ChordOwner, GlobalShortcutApi } from '../../main/windows/chords.ts'

class FakeShortcuts implements GlobalShortcutApi {
  readonly ours = new Set<string>()
  readonly foreign = new Set<string>()
  register(accelerator: string): boolean {
    if (this.foreign.has(accelerator) || this.ours.has(accelerator)) return false
    this.ours.add(accelerator)
    return true
  }
  unregister(accelerator: string): void {
    this.ours.delete(accelerator)
  }
  isRegistered(accelerator: string): boolean {
    return this.ours.has(accelerator)
  }
}

const CHORDS = ['CommandOrControl+Shift+Space', 'CommandOrControl+Shift+G', 'Control+Shift+K', 'Alt+J']
const owner = fc.constantFrom<ChordOwner>('quick-entry', 'hud-snap')
const chord = fc.constantFrom(...CHORDS)
const ops = fc.array(
  fc.oneof(
    fc.record({ op: fc.constant('claim' as const), owner, chord }),
    fc.record({ op: fc.constant('release' as const), owner }),
    fc.record({ op: fc.constant('foreign' as const), chord }),
    fc.constant({ op: 'quit' as const }),
  ),
  { maxLength: 40 },
)

describe('global chords', () => {
  test('each feature holds at most its one chord, a refusal holds nothing, and a quit releases all', () => {
    fc.assert(
      fc.property(ops, run => {
        const system = new FakeShortcuts()
        const chords = new GlobalChords(system)
        const held = new Map<ChordOwner, string>()
        for (const step of run) {
          if (step.op === 'claim') {
            const previous = held.get(step.owner)
            held.delete(step.owner)
            const free = !system.foreign.has(step.chord) && ![...held.values()].includes(step.chord)
            expect(chords.claim(step.owner, step.chord, () => {})).toBe(free || previous === step.chord)
            if (free || previous === step.chord) held.set(step.owner, step.chord)
          } else if (step.op === 'release') {
            chords.release(step.owner)
            held.delete(step.owner)
          } else if (step.op === 'foreign') {
            if (!system.ours.has(step.chord)) system.foreign.add(step.chord)
          } else {
            chords.releaseAll()
            held.clear()
          }
          expect([...system.ours].toSorted()).toEqual([...held.values()].toSorted())
        }
        chords.releaseAll()
        expect(system.ours.size).toBe(0)
      }),
      { numRuns: 1000 },
    )
  })

  const MODIFIERS = [
    'Ctrl',
    'control',
    'CmdOrCtrl',
    'CommandOrControl',
    'Shift',
    'shift',
    'Alt',
    'Option',
    'Super',
    'meta',
  ]
  const KEYS = ['space', 'K', 'k', 'F5', 'f12', '1', '/', 'Plus', 'Up', 'escape', 'Esc', 'nope']

  test('a parsed chord parses to itself, and none is a bare key or Escape', () => {
    fc.assert(
      fc.property(
        fc.array(fc.constantFrom(...MODIFIERS), { maxLength: 4 }),
        fc.constantFrom(...KEYS),
        fc.constantFrom('+', ' + ', '+ '),
        (modifiers, key, glue) => {
          const parsed = parseAccelerator([...modifiers, key].join(glue))
          if (!parsed.ok) return
          expect(parseAccelerator(parsed.accelerator)).toEqual(parsed)
          const parts = parsed.accelerator.split('+')
          expect(parts.length).toBeGreaterThan(1)
          expect(parts.at(-1)).not.toBe('Escape')
        },
      ),
      { numRuns: 2000 },
    )
    expect(parseAccelerator('ctrl + shift + k')).toEqual({ ok: true, accelerator: 'Control+Shift+K' })
    expect(parseAccelerator('Shift+Escape')).toEqual({ ok: false, reason: 'reserved' })
    expect(parseAccelerator('K')).toEqual({ ok: false, reason: 'no-modifier' })
  })
})
