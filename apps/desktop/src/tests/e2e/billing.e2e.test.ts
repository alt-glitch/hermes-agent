/** The desktop signs in with the profile's own Nous grant. This test uses a loopback portal. */
import { expect, test } from 'bun:test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { World } from './world'

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: billing shows the current team's credits and recovers from an unavailable portal`, async () => {
    const world = await World.create([{ text: 'unused' }])
    let available = false
    const requests: string[] = []
    const portal = Bun.serve({
      hostname: '127.0.0.1',
      port: 0,
      fetch(request) {
        if (request.headers.get('Authorization') !== 'Bearer fictional-session')
          return new Response(null, { status: 401 })
        const path = new URL(request.url).pathname
        requests.push(path)
        if (!available) return new Response(null, { status: 503 })
        const org = { id: 'test', name: 'Fixture Org', slug: 'demo', role: 'member' }
        switch (path) {
          case '/api/billing/state':
            return Response.json({
              org,
              balanceUsd: '25.75',
              autoReload: { enabled: false },
              private: 'hidden',
            })
          case '/api/billing/subscription':
            return Response.json({
              org,
              current: {
                tierId: 'test',
                tierName: 'Fixture plan',
                monthlyCredits: '850',
                creditsRemaining: '375',
              },
            })
          default:
            return new Response(null, { status: 404 })
        }
      },
    })
    try {
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      writeFileSync(
        join(world.home, 'auth.json'),
        JSON.stringify({
          providers: {
            nous: {
              access_token: 'fictional-session',
              expires_at: '2099-01-01T00:00:00Z',
              portal_base_url: `http://127.0.0.1:${portal.port}`,
            },
          },
        }),
      )
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      await window.eval("location.hash='#/settings?tab=billing'")
      const failed = '[data-billing-status=unavailable]'
      await window.waitFor(`!!document.querySelector('${failed}')`, 'unavailable portal')
      expect(requests).toContain('/api/billing/state')
      available = true
      await window.click(failed + ' button')
      await window.waitFor("!!document.querySelector('[data-billing-status=ready]')", 'billing summary')
      const body = await window.eval<string>("document.querySelector('[data-billing-status]').innerText")
      expect(requests).toContain('/api/billing/subscription')
      expect(body).toContain('Fixture Org')
      expect(body).toContain('Fixture plan')
      expect(body).toContain('$25.75')
      expect(body).toContain('375')
      expect(body).not.toContain('fictional-session')
      window.close()
    } finally {
      await portal.stop(true)
      world.close()
    }
  }, 120_000)
}
