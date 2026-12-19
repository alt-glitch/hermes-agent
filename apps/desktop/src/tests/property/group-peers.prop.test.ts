import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseId, type PeerRoute } from '@hermes/wire'

import { RENEW_AGAIN_S, RENEW_BEFORE_S, renewalsDue } from '../../bots/group-peers'

const route = fc.record({
  member: fc.constantFrom(...['ana', 'ben', 'cy', 'dee'].flatMap(name => parseId('MemberId', name) ?? [])),
  status: fc.constantFrom('ready', 'needs_reauthorization', 'unavailable', 'missing'),
  left: fc.option(fc.integer({ min: -3600, max: 2 * 86400 }), { nil: null }),
  tried: fc.option(fc.integer({ min: 0, max: 3 * RENEW_AGAIN_S }), { nil: null }),
})

// main's renewPeers: only joined members near the end of their grant, and members whose access ended, are seated
// again by themselves, and none more often than once per RENEW_AGAIN_S; a member that never joined or is away
// keeps its row and waits for Retry.
test('a group seats again by itself only the members main renews, at most once per pause', () => {
  fc.assert(
    fc.property(
      fc.uniqueArray(route, { selector: row => row.member }),
      fc.integer({ min: 1e9, max: 2e9 }),
      (rows, now) => {
        const routes: PeerRoute[] = rows.map(row => ({
          member_id: row.member,
          status: row.status,
          renew_by: row.left === null ? null : now + row.left,
        }))
        const tried = new Map(
          rows.flatMap(row => (row.tried === null ? [] : [[row.member, now - row.tried] as const])),
        )
        const due = new Set<string>(renewalsDue(routes, now, tried))
        for (const row of rows) {
          const wanted =
            (row.status === 'needs_reauthorization' ||
              (row.status === 'ready' && row.left !== null && row.left < RENEW_BEFORE_S)) &&
            (row.tried === null || row.tried >= RENEW_AGAIN_S)
          expect(due.has(row.member)).toBe(wanted)
        }
      },
    ),
  )
})
