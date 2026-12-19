/**
 * Large pastes (main's large-paste.ts): a name made for a paste always reads back as pasted
 * content, also after staging adds `-N`; a person's own file never does; sizes read as main's chip.
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { isLargePaste, isPastedContent, pastedContentName, pasteSizeLabel } from '../../composer/large-paste'
import { holds } from './support/holds'

test('a paste file name reads back as pasted content; other names do not', () => {
  holds(
    fc.property(
      fc.date({ min: new Date(2000, 0, 1), max: new Date(2100, 0, 1), noInvalidDate: true }),
      fc.stringMatching(/^[0-9a-f]{6}$/),
      fc.option(fc.integer({ min: 1, max: 99 }), { nil: null }),
      fc.constantFrom('', '/home/me/.hermes/composer-pastes/', 'C:\\Users\\me\\'),
      (when, hex, staged, dir) => {
        const name = pastedContentName(when, hex)
        expect(name).toMatch(/^pasted_content_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-\d{3}_[0-9a-f]{6}\.txt$/)
        const kept = staged === null ? name : name.replace(/\.txt$/, `-${staged}.txt`)
        expect(isPastedContent(dir + kept)).toBe(true)
      },
    ),
    300,
  )
  for (const own of [
    'notes.txt',
    'pasted_content.txt',
    'my pasted_content_1.txt',
    'pasted_content_1.md',
    'a/pasted_content_x.txt.bak',
  ])
    expect(isPastedContent(own)).toBe(false)
})

test('only a paste over 3,000 characters is large; sizes read in B, KB and MB as main', () => {
  expect(isLargePaste('x'.repeat(3_000))).toBe(false)
  expect(isLargePaste('x'.repeat(3_001))).toBe(true)
  expect([0, 1023, 1024, 3300, 1024 * 1024 - 1, 1024 * 1024, 64 * 1024 * 1024].map(pasteSizeLabel)).toEqual([
    '0 B',
    '1023 B',
    '1.0 KB',
    '3.2 KB',
    '1024.0 KB',
    '1.0 MB',
    '64.0 MB',
  ])
})
