import { expect, test } from 'bun:test'
import fc from 'fast-check'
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
