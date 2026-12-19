/**
 * The palette's ranking and the keyboard's chords, the two rules that decide which command a user
 * reaches.
 *
 * Ranking (main's, as users learned it): a query shows exactly the rows whose label or keywords
 * hold every typed word; a row ranks by how its visible label matches, so a label match is never
 * buried under a keyword-only match; groups order by their best row; equal ranks keep the table's
 * order, which is the tie-break main curated.
 *
 * Chords: every default binding is reached by the key press it names, on Linux and on macOS, and on
 * a non-Latin layout (the physical key decides); a user's own binding replaces the default.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { formerPlace, places } from '../../app/places'
import { loadTranslator } from '../../i18n/load'
import { rank, score, type Rankable } from '../../commands/rank'
import {
  actionsPressedBy,
  bindingsFrom,
  chordOfPress,
  KEY_ACTIONS,
  sameChord,
  type Chord,
  type KeyPress,
} from '../../settings/keymap'
import { holds } from './support/holds'

interface Row extends Rankable {
  readonly id: number
}

const word = fc.string({
  unit: fc.constantFrom('a', 'b', 'c', 'ab', 'to', 'ols'),
  minLength: 1,
  maxLength: 3,
})
const text = fc.array(word, { minLength: 1, maxLength: 3 }).map(words => words.join(' '))

const groups = fc
  .array(
    fc.array(fc.record({ label: text, keywords: fc.array(word, { maxLength: 2 }) }), {
      minLength: 1,
      maxLength: 5,
    }),
    { minLength: 1, maxLength: 4 },
  )
  .map(gs => {
    let id = 0
    return gs.map((items, g) => ({ id: `g${g}`, items: items.map(item => ({ ...item, id: id++ })) }))
  })

const query = fc.oneof(text, fc.constantFrom('', '  ', 'A', 'TO OLS'))

const matches = (row: Rankable, q: string): boolean =>
  q
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(term => term !== '')
    .every(
      term => row.label.toLowerCase().includes(term) || row.keywords.join(' ').toLowerCase().includes(term),
    )

describe('palette ranking', () => {
  test('a blank query shows the table as it is', () => {
    holds(
      fc.property(groups, gs => {
        expect(rank(gs, '   ')).toEqual(gs)
      }),
      300,
    )
  })

  test('a query shows exactly the rows holding every typed word', () => {
    holds(
      fc.property(groups, query, (gs, q) => {
        if (q.trim() === '') return
        const shown = new Set(rank(gs, q).flatMap(group => group.items.map(item => item.id)))
        const expected = new Set(
          gs.flatMap(group => group.items.filter(item => matches(item, q)).map(item => item.id)),
        )
        expect(shown).toEqual(expected)
      }),
      1000,
    )
  })

  test('rows order by rank within a group, ties in table order; groups by their best row', () => {
    holds(
      fc.property(groups, query, (gs, q) => {
        if (q.trim() === '') return
        const needle = q.trim().toLowerCase()
        const ranked = rank(gs, q)
        const best = ranked.map(group => score(group.items[0] as Row, needle))
        expect(best).toEqual(best.toSorted((a, b) => b - a))
        for (const group of ranked) {
          for (let i = 1; i < group.items.length; i++) {
            const a = group.items[i - 1] as Row
            const b = group.items[i] as Row
            const [sa, sb] = [score(a, needle), score(b, needle)]
            expect(sa).toBeGreaterThanOrEqual(sb)
            if (sa === sb) expect(a.id).toBeLessThan(b.id)
          }
        }
      }),
      1000,
    )
  })

  test('a row whose label holds the query is never below one found only by its keywords', () => {
    holds(
      fc.property(groups, query, (gs, q) => {
        const needle = q.trim().toLowerCase()
        if (needle === '') return
        const terms = needle.split(/\s+/)
        const inLabel = (row: Rankable) => row.label.toLowerCase().includes(needle)
        const keywordOnly = (row: Rankable) => terms.every(term => !row.label.toLowerCase().includes(term))
        const ranked = rank(gs, q)
        for (const group of ranked) {
          const firstKeywordOnly = group.items.findIndex(keywordOnly)
          const lastInLabel = group.items.findLastIndex(inLabel)
          if (firstKeywordOnly !== -1 && lastInLabel !== -1)
            expect(lastInLabel).toBeLessThan(firstKeywordOnly)
        }
        const firstKeywordGroup = ranked.findIndex(group => group.items.every(keywordOnly))
        const lastLabelGroup = ranked.findLastIndex(group => group.items.some(inLabel))
        if (firstKeywordGroup !== -1 && lastLabelGroup !== -1)
          expect(lastLabelGroup).toBeLessThan(firstKeywordGroup)
      }),
      1000,
    )
  })

  test('typing "tools" highlights the row named Tools, not one that only lists it as a keyword', () => {
    const table = [
      { id: 'go', items: [{ id: 1, label: 'Capabilities', keywords: ['skills', 'tools'] }] },
      { id: 'settings', items: [{ id: 2, label: 'Tools', keywords: ['settings'] }] },
    ]
    expect(rank(table, 'tools')[0]?.items[0]?.label).toBe('Tools')
  })
})

/** The press a chord names, as a browser reports it on `platform` with `layout`'s printed key. */
const pressOf = (chord: Chord, platform: string, cyrillic: boolean): KeyPress | null => {
  const key = chord.at(-1) ?? ''
  const codes: Record<string, string> = {
    ',': 'Comma',
    '.': 'Period',
    '/': 'Slash',
    '\\': 'Backslash',
    '[': 'BracketLeft',
    ']': 'BracketRight',
    '`': 'Backquote',
  }
  const named: Record<string, string> = {
    '↵': 'Enter',
    '⇥': 'Tab',
    PgUp: 'PageUp',
    PgDn: 'PageDown',
    '↑': 'ArrowUp',
    '↓': 'ArrowDown',
    Esc: 'Escape',
  }
  let code: string
  let printed: string
  if (/^[A-Z]$/.test(key)) [code, printed] = [`Key${key}`, cyrillic ? 'л' : key.toLowerCase()]
  else if (/^\d$/.test(key)) [code, printed] = [`Digit${key}`, key]
  else if (codes[key] !== undefined) [code, printed] = [codes[key], cyrillic ? 'б' : key]
  else if (named[key] !== undefined) [code, printed] = [named[key], named[key]]
  else return null
  const mod = chord.includes('Mod')
  return {
    key: printed,
    code,
    ctrlKey: platform === 'darwin' ? false : mod,
    metaKey: platform === 'darwin' ? mod : false,
    altKey: chord.includes('Alt'),
    shiftKey: chord.includes('Shift'),
  }
}

const bound = KEY_ACTIONS.filter(action => action.fixed !== true).flatMap(action =>
  action.chords.map(chord => ({ id: action.id, chord })),
)

describe('keyboard chords', () => {
  test('every default binding is reached by the press it names, on any platform and layout', () => {
    holds(
      fc.property(
        fc.constantFrom(...bound),
        fc.constantFrom('linux', 'win32', 'darwin'),
        fc.boolean(),
        ({ id, chord }, platform, cyrillic) => {
          const press = pressOf(chord, platform, cyrillic)
          if (press === null) return
          const pressed = chordOfPress(press, platform)
          expect(pressed).not.toBeNull()
          expect(sameChord(pressed as Chord, chord)).toBe(true)
          expect(actionsPressedBy(pressed as Chord, {})).toContain(id)
        },
      ),
      500,
    )
  })

  test("a user's binding replaces the default: the old chord stops, the new one runs", () => {
    holds(
      fc.property(fc.constantFrom(...bound), ({ id, chord }) => {
        const fresh: Chord = ['Mod', 'Alt', 'Shift', 'F9']
        const user = { [id]: [fresh] }
        expect(actionsPressedBy(chord, user)).not.toContain(id)
        expect(actionsPressedBy(fresh, user)).toEqual([id])
      }),
      200,
    )
  })

  test('a stored binding table keeps each well-formed entry; a malformed one leaves its action on the default', () => {
    const good = fc.array(fc.array(fc.constantFrom('Mod', 'Shift', 'K', 'F9'), { maxLength: 3 }), {
      maxLength: 2,
    })
    const bad = fc.oneof(
      fc.constant(null),
      fc.string(),
      fc.integer(),
      fc.constant({}),
      fc.constant([['K', 3]]),
      fc.constant(['K']),
    )
    holds(
      fc.property(
        fc.dictionary(
          fc.constantFrom(...bound.map(b => b.id)),
          fc.oneof(
            good.map(g => ({ g })),
            bad.map(b => ({ b })),
          ),
        ),
        table => {
          const stored = Object.fromEntries(
            Object.entries(table).map(([id, v]) => [id, 'g' in v ? v.g : v.b]),
          )
          const read = bindingsFrom(JSON.stringify(stored))
          for (const [id, v] of Object.entries(table)) {
            if ('g' in v) expect(read[id]).toEqual(v.g)
            else expect(Object.hasOwn(read, id)).toBe(false)
          }
          expect(Object.keys(read).length).toBe(Object.values(table).filter(v => 'g' in v).length)
        },
      ),
      300,
    )
    for (const raw of [undefined, '', 'not json', '[]', 'null', '3', '"x"'])
      expect(bindingsFrom(raw)).toEqual({})
  })

  test('Ctrl on macOS is not Cmd', () => {
    const press = { key: 'k', code: 'KeyK', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false }
    expect(actionsPressedBy(chordOfPress(press, 'darwin') as Chord, {})).toEqual([])
    expect(actionsPressedBy(chordOfPress(press, 'linux') as Chord, {})).toContain('nav.commandPalette')
  })
})

test('the guide and palette share translated destination names and match legacy terms', async () => {
  const t = await loadTranslator('en')
  const catalog = places(t)
  for (const [term, destination] of [
    ['session', 'Chats'],
    ['PROF', 'Agents'],
    ['artifacts', 'Library'],
    ['  scheduled   JOBS ', 'Routines'],
    ['gateways', 'Machines'],
  ] as const) {
    const match = formerPlace(t, term)
    expect(match && catalog[match.key].name).toBe(destination)
  }
  expect(formerPlace(t, 'pr')).toBeNull()
  expect(formerPlace(t, 'projects')).toBeNull()
  expect(formerPlace(t, 'sessions about planning')).toBeNull()
  const french = await loadTranslator('fr')
  expect(formerPlace(french, 'TÂCHES cron')?.key).toBe('routines')
  expect(formerPlace(french, 'artifact')?.key).toBe('library')
})
