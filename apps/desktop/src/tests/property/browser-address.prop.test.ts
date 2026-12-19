import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { asAsked, remember, type Forwards } from '../../browser/forwards'
import { addressOf } from '../../browser/tabs'
import { holds } from './support/holds'

test('browser address guesses plain HTTP only for local development hosts', () => {
  expect(addressOf('localhost:8123/page')).toBe('http://localhost:8123/page')
  expect(addressOf('[::1]:5100')).toBe('http://[::1]:5100/')
  expect(addressOf('localhost.example:8080')).toBe('https://localhost.example:8080/')
  expect(addressOf('http://example.test')).toBe('http://example.test/')
  expect(addressOf('file:///tmp/example.html')).toBe('file:///tmp/example.html')
  for (const url of [
    '',
    'not an address',
    'JaVaScRiPt:1',
    'java\nscript:2',
    'data:text/plain,sample',
    'devtools://example',
    'about:blank',
    'blob:https://example.test/id',
    'https://user@example.test/a',
  ])
    expect(addressOf(url)).toBeNull()
  holds(
    fc.property(fc.string(), value => {
      const parsed = addressOf(value)
      if (!parsed) return
      expect(['https:', 'http:', 'file:']).toContain(new URL(parsed).protocol)
      expect(addressOf(parsed)).toBe(parsed)
    }),
    500,
  )
})

// Harness 60: a remote host's localhost loads through a forward on this machine; the page's address
// (what the bar shows, what a relaunch reopens) stays the one asked for, path, query and hash kept.
test('a forwarded page keeps the address it was asked for; other addresses pass through', () => {
  const host = fc.constantFrom('localhost', '127.0.0.1', '[::1]')
  const path = fc.webPath()
  const query = fc.option(fc.webQueryParameters(), { nil: undefined })
  holds(
    fc.property(
      host,
      fc.integer({ min: 1, max: 65535 }),
      fc.integer({ min: 1024, max: 65535 }),
      path,
      query,
      fc.webUrl(),
      (name, port, local, p, q, other) => {
        const forwards: Forwards = new Map()
        const asked = `http://${name}:${port}`
        remember(forwards, `${asked}/`, `http://127.0.0.1:${local}/`)
        const tail = `${p.startsWith('/') ? p : '/' + p}${q === undefined ? '' : '?' + q}`
        const shown = asAsked(forwards, `http://127.0.0.1:${local}${tail}`)
        expect(shown).toBe(new URL(`${asked}${tail}`).origin + tail)
        // Not forwarded: as it is.
        if (new URL(other).origin !== `http://127.0.0.1:${local}`)
          expect(asAsked(forwards, other)).toBe(other)
        expect(asAsked(forwards, 'about:blank')).toBe('about:blank')
      },
    ),
    300,
  )
})
