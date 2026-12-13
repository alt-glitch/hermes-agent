import { expect } from 'bun:test'
import type { TrayStatus } from '@hermes/desktop-ipc'
import { until, type Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// The app test runs without a tray host (no session bus under xvfb): the choice is stored and
// reported, the tray is not (tests/e2e/tray.test.ts runs with a host).
export const trayRows = (d: () => Driver): Rows => ({
  'tray.status': async () => {
    expect(await d().invoke<TrayStatus>('tray.status')).toEqual({ enabled: false, available: false })
  },
  'tray.set': async () => {
    expect(await d().refused('tray.set', { enabled: 'yes' })).toContain('tray.set')
    expect(await d().invoke<TrayStatus>('tray.set', { enabled: true })).toEqual({
      enabled: true,
      available: false,
    })
    expect(await d().invoke<TrayStatus>('tray.status')).toEqual({ enabled: true, available: false })
    expect(await d().invoke<TrayStatus>('tray.set', { enabled: false })).toEqual({
      enabled: false,
      available: false,
    })
  },
  'tray.changed': async () => {
    await d().invoke('tray.set', { enabled: true })
    await d().invoke('tray.set', { enabled: false })
    const seen = await until(
      async () => {
        const pushed = (await d().pushes('tray.changed')) as TrayStatus[]
        return pushed.some(p => p.enabled) && pushed.at(-1)?.enabled === false ? pushed : null
      },
      5000,
      'tray.changed on and off',
    )
    expect(seen.every(p => !p.available)).toBe(true)
  },
})
