/**
 * T22 in the renderer: a location is parsed once into a `Route` and printed by one formatter, so
 * what the app navigates to is what it shows, whatever characters a session id or a query holds
 * (notes/bugclasses/desktop-tui-state.md: check the parsed value, never the raw string).
 *
 * - Every route the app can make survives formatting and parsing unchanged.
 * - Any hash at all parses to a route that is a fixpoint: printing and parsing it again changes
 *   nothing, so a hash typed by hand, a deep link or a stale bookmark cannot drift on reload.
 */

import { describe, expect, test } from 'bun:test'
import { isId, type SessionId } from '@hermes/wire'
import fc from 'fast-check'

import { formatRoute, PAGES, parseRoute, type Route } from '../../app/routes'
import { holds } from './support/holds'

const RESERVED: ReadonlySet<string> = new Set([...PAGES, 'new', 'sessions'])

/** Session ids as users and imports produce them, including the characters a URL treats specially. */
const sessionId = fc
  .string({
    unit: fc.constantFrom('a', 'Z', '0', '_', '-', '/', '?', '#', '%', '&', '=', ' ', '.', 'é', '漢'),
    minLength: 1,
    maxLength: 12,
  })
  .filter(id => !RESERVED.has(id))
  .filter((id): id is SessionId => isId('SessionId', id))

const name = fc
  .string({ unit: fc.constantFrom('a', 'b', '-', '_', '1', ' ', '&', '='), minLength: 1, maxLength: 6 })
  .filter(s => s.trim() === s)

const route: fc.Arbitrary<Route> = fc.oneof(
  fc.constant<Route>({ kind: 'new-chat' }),
  fc.record({
    kind: fc.constant('session' as const),
    session: sessionId,
    owner: fc.option(
      fc.oneof(
        fc.record({ connection: fc.constant('local'), profile: name }),
        fc.record({ connection: name.filter(c => c !== 'local'), profile: name }),
      ),
      { nil: null },
    ),
  }),
  fc.record({
    kind: fc.constant('page' as const),
    page: fc.constantFrom(...PAGES),
    query: fc.dictionary(name, fc.string({ maxLength: 6 }), { maxKeys: 3 }),
  }),
)

describe('routes', () => {
  test('counterexample: a session named like a page keeps its long form and stays a session', () => {
    for (const hash of ['#/sessions/settings', '#/sessions/new', '#/sessions/sessions', '#/sessions/cron']) {
      const parsed = parseRoute(hash)
      expect(parsed.kind).toBe('session')
      expect(parseRoute(`#${formatRoute(parsed)}`)).toEqual(parsed)
    }
  })

  test('a route the app makes comes back from its location unchanged', () => {
    holds(
      fc.property(route, r => {
        expect(parseRoute(`#${formatRoute(r)}`)).toEqual(r)
      }),
      1000,
    )
  })

  test('any hash parses to a route that printing and parsing again leaves as it is', () => {
    const hash = fc.string({
      unit: fc.constantFrom(
        '/',
        '.',
        '%',
        '2',
        'e',
        'E',
        'F',
        '?',
        '#',
        '&',
        '=',
        'a',
        's',
        'settings',
        'sessions/',
        'profile',
        'connection',
      ),
      maxLength: 16,
    })
    holds(
      fc.property(hash, h => {
        const once = parseRoute(h)
        expect(parseRoute(formatRoute(once))).toEqual(once)
      }),
      2000,
    )
  })

  test('counterexample: a session id holding a slash or a question mark is one session, not a path and a query', () => {
    const id = 'a/b?c=1'
    if (!isId('SessionId', id)) throw new Error('a valid session id')
    const r: Route = { kind: 'session', session: id, owner: null }
    expect(parseRoute(formatRoute(r))).toEqual(r)
  })
})
