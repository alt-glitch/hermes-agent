/**
 * The right-click menu's rows (menus/edit-context.tsx `editEntries`), main's app-context-menu `dom`
 * sections, over random targets: in a field, Cut and Copy need a selection and Paste is never greyed
 * out on a clipboard probe (#91553); Select all needs text; the spell checker's rows come first, at
 * most five suggestions and Add to dictionary, and only in a field; selected text elsewhere gets one
 * Copy; a link gets Copy URL, and Open in external browser only for a web or mail address; a picture
 * gets Copy image; separators only ever sit between sections.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { loadTranslator } from '../../i18n/load'
import {
  editEntries,
  guestTarget,
  hasEntries,
  type EditActions,
  type EditTarget,
  type GuestParams,
} from '../../menus/edit-context'
import type { MenuEntry } from '../../menus/menu'

const t = await loadTranslator('en')

const target: fc.Arbitrary<EditTarget> = fc.record({
  editable: fc.constant(null),
  field: fc.option(fc.record({ selected: fc.boolean(), empty: fc.boolean() }), { nil: null }),
  link: fc.constantFrom('', 'https://example.com/a', 'mailto:a@b.c', '/relative', 'javascript:alert(1)'),
  onImage: fc.boolean(),
  imageUrl: fc.constantFrom('', 'https://example.com/a.png', 'data:image/png;base64,AA=='),
  selection: fc.constantFrom('', 'some words'),
})
const spelling = fc.option(
  fc.record({
    word: fc.constant('helo'),
    suggestions: fc.array(fc.string({ minLength: 1, maxLength: 8 }), { maxLength: 9 }),
  }),
  { nil: null },
)

const calls: string[] = []
const actions: EditActions = {
  edit: action => calls.push(`edit:${action}`),
  selectAll: () => calls.push('selectAll'),
  spell: (action, word) => calls.push(`spell:${action}:${word}`),
  copyText: text => calls.push(`copy:${text}`),
  openExternal: url => calls.push(`open:${url}`),
}

const item = (entries: MenuEntry[], key: string) => {
  const found = entries.find(entry => entry.key === key)
  return found?.kind === 'item' ? found : undefined
}

test('the rows follow the target as main draws them', () => {
  fc.assert(
    fc.property(target, spelling, (at, spell) => {
      const entries = editEntries(at, spell, actions, key => t.t(key))
      const keys = entries.map(entry => entry.key)
      expect(entries.length > 0).toBe(hasEntries(at))
      // Separators only between sections.
      expect(entries[0]?.kind).not.toBe('separator')
      expect(entries.at(-1)?.kind).not.toBe('separator')
      for (const [index, entry] of entries.entries())
        if (entry.kind === 'separator') expect(entries[index + 1]?.kind).not.toBe('separator')
      if (at.field !== null) {
        expect(item(entries, 'edit-cut')?.disabled).toBe(!at.field.selected)
        expect(item(entries, 'edit-copy')?.disabled).toBe(!at.field.selected)
        expect(item(entries, 'edit-paste')?.disabled).toBeUndefined()
        expect(item(entries, 'edit-select-all')?.disabled).toBe(at.field.empty)
        expect(keys).not.toContain('selection-copy')
        const spells = keys.filter(key => key.startsWith('spell-') && key !== 'spell-add')
        if (spell === null) expect(keys).not.toContain('spell-add')
        else {
          expect(spells.length).toBe(Math.min(5, spell.suggestions.length))
          expect(keys).toContain('spell-add')
          expect(keys.indexOf('spell-add')).toBeLessThan(keys.indexOf('edit-cut'))
        }
      } else {
        expect(keys.some(key => key.startsWith('edit-') || key.startsWith('spell-'))).toBe(false)
        expect(keys.includes('selection-copy')).toBe(at.selection !== '')
      }
      expect(keys.includes('link-copy')).toBe(at.link !== '')
      expect(keys.includes('link-open-external')).toBe(/^(https?|mailto):/.test(at.link))
      expect(keys.includes('image-copy')).toBe(at.onImage)
      expect(keys.includes('image-copy-address')).toBe(at.onImage && at.imageUrl.startsWith('https:'))
    }),
  )
})

test('each row does what it says', () => {
  const at: EditTarget = {
    editable: null,
    field: { selected: true, empty: false },
    link: 'https://example.com/a',
    onImage: false,
    imageUrl: '',
    selection: '',
  }
  const entries = editEntries(at, { word: 'helo', suggestions: ['hello', 'help'] }, actions, key => t.t(key))
  calls.length = 0
  for (const key of [
    'link-open-external',
    'link-copy',
    'spell-hello',
    'spell-add',
    'edit-cut',
    'edit-copy',
    'edit-paste',
    'edit-select-all',
  ])
    item(entries, key)?.onSelect?.()
  expect(calls).toEqual([
    'open:https://example.com/a',
    'copy:https://example.com/a',
    'spell:replace:hello',
    'spell:learn:helo',
    'edit:cut',
    'edit:copy',
    'edit:paste',
    'selectAll',
  ])
  expect(entries.map(entry => (entry.kind === 'item' ? entry.label : '—'))).toEqual([
    'Open in external browser',
    'Copy URL',
    '—',
    'hello',
    'help',
    'Add to dictionary',
    '—',
    'Cut',
    'Copy',
    'Paste',
    '—',
    'Select all',
  ])
})

test("a click in the in-app browser reads Chromium's verdicts; its dictionary is not offered yet", () => {
  const params: GuestParams = {
    x: 811,
    y: 246,
    linkURL: '',
    srcURL: 'https://example.com/cat.png',
    mediaType: 'none',
    isEditable: true,
    selectionText: '  ',
    misspelledWord: 'helo',
    dictionarySuggestions: ['hello'],
    editFlags: { canCut: false, canCopy: false, canSelectAll: true },
  }
  const at = guestTarget(params)
  expect(at).toEqual({
    editable: null,
    field: { selected: false, empty: false },
    link: '',
    onImage: false,
    imageUrl: '',
    selection: '',
  })
  const entries = editEntries(at, { word: 'helo', suggestions: ['hello'] }, actions, key => t.t(key), false)
  expect(entries.map(entry => entry.key)).toEqual([
    'spell-hello',
    'separator-1',
    'edit-cut',
    'edit-copy',
    'edit-paste',
    'separator-2',
    'edit-select-all',
  ])
  expect(
    guestTarget({ ...params, isEditable: false, mediaType: 'image', selectionText: 'cat' }),
  ).toMatchObject({
    field: null,
    onImage: true,
    imageUrl: 'https://example.com/cat.png',
    selection: 'cat',
  })
})
