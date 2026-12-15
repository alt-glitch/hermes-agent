/**
 * The browser's loopback forwards over SSH (main's preview-reach.ts and its tests, 0600738f6d)
 * keep their rules under any sequence of page loads, clock steps, failed forwards and connection
 * changes:
 *
 * - a loopback URL (localhost, 127.0.0.1, 0.0.0.0, ::1; any port; http or https) comes back on
 *   127.0.0.1 at the forward's local port, as http, with its path, query and hash; anything else
 *   comes back null and opens nothing;
 * - one forward per remote port while its 15-minute lease lasts (pages of one dev server share a
 *   tunnel), a new one after it expires, and the expired one closed;
 * - a forward that failed, or found the connection gone, is not kept: the next load asks again;
 * - closeAll closes every forward it opened; no forward is ever closed twice or left open;
 * - the local end of an open forward (the page's address after a forwarded load) is never forwarded.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { LoopbackLeases, REACH_LEASE_MS } from '../../main/connections/loopback-reach.ts'

const HOSTS = ['localhost', '127.0.0.1', '0.0.0.0', '[::1]', 'LOCALHOST', 'example.com', '10.0.0.2']
const PORTS = [3000, 5173, 8080]

type Step =
  | {
      kind: 'load'
      host: string
      port: number
      scheme: 'http' | 'https'
      path: string
      outcome: 'ok' | 'gone' | 'fail'
    }
  | { kind: 'wait'; ms: number }
  | { kind: 'closeAll' }

const step: fc.Arbitrary<Step> = fc.oneof(
  fc.record({
    kind: fc.constant('load' as const),
    host: fc.constantFrom(...HOSTS),
    port: fc.constantFrom(...PORTS),
    scheme: fc.constantFrom('http' as const, 'https' as const),
    path: fc.constantFrom('/', '/about', '/docs?q=1#top', '/a%20b?x=y&z#h'),
    outcome: fc.constantFrom('ok' as const, 'ok' as const, 'ok' as const, 'gone' as const, 'fail' as const),
  }),
  fc.record({
    kind: fc.constant('wait' as const),
    ms: fc.constantFrom(1000, REACH_LEASE_MS / 2, REACH_LEASE_MS),
  }),
  fc.record({ kind: fc.constant('closeAll' as const) }),
)

const LOOPBACK = new Set(['localhost', '127.0.0.1', '0.0.0.0', '[::1]'])

describe('loopback reach', () => {
  test('forwards follow their leases under any sequence', async () => {
    await fc.assert(
      fc.asyncProperty(fc.array(step, { maxLength: 40 }), async steps => {
        let now = 0
        let nextPort = 40_000
        const open = new Map<number, number>() // local port -> remote port, forwards not closed
        const closed: number[] = []
        let outcome: 'ok' | 'gone' | 'fail' = 'ok'
        let opens = 0
        const leases = new LoopbackLeases(
          async remotePort => {
            opens += 1
            if (outcome === 'gone') return null
            if (outcome === 'fail') throw new Error('forward refused')
            const localPort = nextPort++
            open.set(localPort, remotePort)
            return {
              localPort,
              close: () => {
                expect(open.has(localPort)).toBe(true)
                open.delete(localPort)
                closed.push(localPort)
              },
            }
          },
          () => now,
        )
        // The model: remote port -> [local port, expiry] of the live lease.
        const live = new Map<number, { local: number; until: number }>()
        try {
          for (const s of steps) {
            if (s.kind === 'wait') {
              now += s.ms
              continue
            }
            if (s.kind === 'closeAll') {
              leases.closeAll()
              await Promise.resolve()
              live.clear()
              expect(open.size).toBe(0)
              continue
            }
            outcome = s.outcome
            const url = `${s.scheme}://${s.host}:${s.port}${s.path}`
            const before = opens
            const held = live.get(s.port)
            const result = await leases.resolve(url).catch(() => 'threw' as const)
            await Promise.resolve()
            if (!LOOPBACK.has(s.host.toLowerCase())) {
              expect(result).toBeNull()
              expect(opens).toBe(before)
              continue
            }
            if (held !== undefined && held.until > now) {
              // Inside the lease: the same forward, nothing new opened.
              expect(opens).toBe(before)
              const reached = new URL(result as string)
              expect(reached.port).toBe(String(held.local))
              continue
            }
            if (held !== undefined) {
              // Expired: closed, and a new one asked for.
              expect(open.has(held.local)).toBe(false)
              live.delete(s.port)
            }
            expect(opens).toBe(before + 1)
            if (s.outcome === 'fail') {
              expect(result).toBe('threw')
              continue
            }
            if (s.outcome === 'gone') {
              expect(result).toBeNull()
              continue
            }
            const reached = new URL(result as string)
            const asked = new URL(url)
            expect(reached.hostname).toBe('127.0.0.1')
            expect(reached.protocol).toBe('http:')
            expect(`${reached.pathname}${reached.search}${reached.hash}`).toBe(
              `${asked.pathname}${asked.search}${asked.hash}`,
            )
            live.set(s.port, { local: Number(reached.port), until: now + REACH_LEASE_MS })
            // The page's own address after the load (a reload, a pop-out) is this machine's end of
            // the forward: never forwarded again to that port on the host.
            const again = opens
            expect(await leases.resolve(reached.toString())).toBeNull()
            expect(opens).toBe(again)
          }
          // At most one forward per remote port is open, and it is a live lease's.
          expect(open.size).toBe(live.size)
          expect(leases.size).toBe(live.size)
        } finally {
          leases.closeAll()
          await Promise.resolve()
        }
        expect(open.size).toBe(0)
        expect(new Set(closed).size).toBe(closed.length)
      }),
      { numRuns: 300 },
    )
  })
})
