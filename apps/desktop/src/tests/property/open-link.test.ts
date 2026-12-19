/**
 * The notice for a link that did not open (app/open-link.ts), main's external-open-failed dialog:
 * the address is in it with a Copy link action, and a local path gets main's "File not found"
 * wording instead of "no browser" (main tags a missing file `missing-file`).
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { isLocalLink, isOpenableLink, openFailure } from '../../app/open-link'
import { loadTranslator } from '../../i18n/load'

const t = await loadTranslator('en')

test('a web address that did not open: no browser, the address, Copy link', () => {
  const copied: string[] = []
  const url = 'https://example.com/a?b=1&c=2'
  const notice = openFailure(url, t, () => copied.push(url))
  expect(notice).toMatchObject({
    kind: 'error',
    title: 'Couldn’t open this link',
    message: `No browser is registered to open this address. Copy the link and open it manually.\n${url}`,
    action: { label: 'Copy link' },
  })
  notice.action?.run()
  expect(copied).toEqual([url])
})

test('a local path that did not open is a missing file', () => {
  for (const path of [
    '/home/u/report.pdf',
    '~/notes.md',
    'C:\\Users\\u\\a.txt',
    '\\\\server\\share\\a',
    'file:///tmp/x',
  ])
    expect(openFailure(path, t, () => {})).toMatchObject({
      title: 'File not found',
      message: `This file does not exist — it may have been deleted or moved, or it lives on another machine.\n${path}`,
    })
  // `//host/x` is a web address (main absolutizes it to https), not a path.
  expect(isLocalLink('//cdn.example.com/x.png')).toBe(false)
})

test('every link is one of the two kinds, and the address is always in the notice', () => {
  fc.assert(
    fc.property(fc.oneof(fc.webUrl(), fc.string()), url => {
      const notice = openFailure(url, t, () => {})
      expect(notice.message.endsWith(`\n${url}`)).toBe(true)
      expect(notice.title).toBe(isLocalLink(url) ? 'File not found' : 'Couldn’t open this link')
    }),
  )
})

test('only a link the opener acts on gets a notice when it does not open (main rejects the rest quietly)', () => {
  for (const url of [
    'https://x.com',
    'MAILTO:a@b.c',
    '//cdn.example.com/x',
    '/tmp/a',
    '~/a',
    'C:\\a',
    'file:///a',
  ])
    expect(isOpenableLink(url)).toBe(true)
  for (const url of ['#section', 'docs/x.md', 'javascript:alert(1)', 'hermes://x', 'vscode://file/x', ''])
    expect(isOpenableLink(url)).toBe(false)
})
