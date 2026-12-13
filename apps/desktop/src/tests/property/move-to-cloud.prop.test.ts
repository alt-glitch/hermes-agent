/** main's retired /move-to-cloud route: where it forwards, and what an OS link may carry to it. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { deepLinkAction } from '../../app/deep-links'
import { formatRoute, parseRoute } from '../../app/routes'
import { backupRouteFor } from '../../move-to-cloud/move-to-cloud-page'

test("forwards to Backup & Transfer keeping the agent it names (main's backup-palette test)", () => {
  expect(formatRoute(backupRouteFor({ agent: "Sam's agent" }))).toBe(
    '/settings?tab=backup&cloudAgent=Sam%27s+agent',
  )
  expect(formatRoute(backupRouteFor({}))).toBe('/settings?tab=backup')
  expect(formatRoute(backupRouteFor({ agent: '   ' }))).toBe('/settings?tab=backup')
})

test('any agent name survives the forward and the next parse unchanged, trimmed', () => {
  fc.assert(
    fc.property(fc.string({ unit: 'grapheme', maxLength: 80 }), name => {
      const route = parseRoute(formatRoute(backupRouteFor({ agent: name })))
      const expected = name.trim()
      expect(route).toEqual({
        kind: 'page',
        page: 'settings',
        query: expected ? { tab: 'backup', cloudAgent: expected } : { tab: 'backup' },
      })
    }),
  )
})

const open = (name: string, params: Record<string, string>) => deepLinkAction({ kind: 'open', name, params })

test('an OS link names the agent and nothing else: no profile, connection or control text', () => {
  expect(open('move-to-cloud', { agent: " Sam's agent ", profile: 'other', connection: 'remote' })).toEqual({
    route: { kind: 'page', page: 'move-to-cloud', query: { agent: "Sam's agent" } },
  })
  expect(open('settings', { tab: 'backup', cloudAgent: 'Night owl', profile: 'other' })).toEqual({
    route: { kind: 'page', page: 'settings', query: { tab: 'backup', cloudAgent: 'Night owl' } },
  })
  for (const agent of ['', '   ', 'a\nb', 'evil‮agent', 'x'.repeat(129)]) {
    expect(open('move-to-cloud', { agent })).toEqual({
      route: { kind: 'page', page: 'move-to-cloud', query: {} },
    })
  }
  // The key belongs to its page: another page does not take it.
  expect(open('cron', { agent: 'Night owl', cloudAgent: 'Night owl' })).toEqual({
    route: { kind: 'page', page: 'cron', query: {} },
  })
})
