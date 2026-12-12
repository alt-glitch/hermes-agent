import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { findKey, matchesIn } from '../../commands/find'
import { holds } from './support/holds'

test('page search offsets are literal, case insensitive and valid even when lowercasing changes length', () => {
  expect(matchesIn('İ😀[a] [A]', '[A]')).toEqual([
    { start: 3, end: 6 },
    { start: 7, end: 10 },
  ])
  expect(matchesIn('abc', '')).toEqual([])
  holds(
    fc.property(fc.string({ minLength: 1 }), query => {
      expect(matchesIn(query + query, query)).toEqual([
        { start: 0, end: query.length },
        { start: query.length, end: query.length * 2 },
      ])
    }),
    300,
  )
})

test('page search leaves IME, Alt and non-field Enter alone', () => {
  const enter = {
    key: 'Enter',
    keyCode: 13,
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    isComposing: false,
  }
  expect(findKey(enter, false)).toBeNull()
  expect(findKey(enter, true)).toBe('next')
  expect(findKey({ ...enter, shiftKey: true }, true)).toBe('previous')
  expect(findKey({ ...enter, key: 'G', ctrlKey: true, shiftKey: true }, false)).toBe('previous')
  expect(findKey({ ...enter, key: 'g', metaKey: true, altKey: true }, true)).toBeNull()
  expect(findKey({ ...enter, key: 'Escape' }, false)).toBe('close')
  for (const key of ['Enter', 'Escape']) {
    expect(findKey({ ...enter, key, isComposing: true }, true)).toBeNull()
    expect(findKey({ ...enter, key, keyCode: 229 }, true)).toBeNull()
  }
})
