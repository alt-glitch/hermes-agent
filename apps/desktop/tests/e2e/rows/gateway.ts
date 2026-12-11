import { expect } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { GatewayServiceResult, GatewayServiceStatus } from '@hermes/desktop-ipc'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

const status = (result: GatewayServiceResult): GatewayServiceStatus => {
  if (!result.ok) throw new Error(result.message)
  return result.status
}

/**
 * Start-at-login on the app every row shares, whose `hermes` is the stand-in (main's
 * service-status contract on a JSON file). Failures, timeouts and older CLIs run in
 * `tests/integration/gateway-service.test.ts`.
 */
export const gatewayRows = (d: () => Driver): Rows => ({
  'gatewayService.status': async () => {
    expect(status(await d().invoke<GatewayServiceResult>('gatewayService.status'))).toEqual({
      available: true,
      backend: 'systemd',
      installed: false,
      enabled: false,
      choice: null,
      managed: false,
      reason: null,
    })
  },
  'gatewayService.set': async () => {
    const on = status(await d().invoke<GatewayServiceResult>('gatewayService.set', { enabled: true }))
    expect(on).toMatchObject({ installed: true, enabled: true, choice: 'install' })
    const off = status(await d().invoke<GatewayServiceResult>('gatewayService.set', { enabled: false }))
    expect(off).toMatchObject({ installed: false, enabled: false, choice: 'decline' })
    const calls = readFileSync(join(d().app.dir, 'standin', 'gateway-service-calls.jsonl'), 'utf8')
    expect(calls).toContain('"uninstall","--decline","--keep-running"')
    expect(await d().refused('gatewayService.set', { enabled: 'yes' })).toContain('gatewayService.set')
  },
  'gatewayService.changed': async () => {
    const seen = (await d().pushes('gatewayService.changed')) as GatewayServiceStatus[]
    expect(seen.map(s => s.enabled)).toEqual([true, false])
  },
})
