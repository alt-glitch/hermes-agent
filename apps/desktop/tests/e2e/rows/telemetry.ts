import { expect } from 'bun:test'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// The stand-in renderer never claims the startup time itself, so the first claim is this row's.
export const telemetryRows = (d: () => Driver): Rows => ({
  'telemetry.startup.claim': async () => {
    const first = await d().invoke<number | null>('telemetry.startup.claim')
    expect(typeof first).toBe('number')
    expect(first ?? -1).toBeGreaterThanOrEqual(0)
    // Once per launch: a reload or another window gets nothing.
    expect(await d().invoke<number | null>('telemetry.startup.claim')).toBeNull()
  },
  'telemetry.setEnabled': async () => {
    expect(await d().refused('telemetry.setEnabled', { profile: '../x', on: true })).toContain(
      'telemetry.setEnabled',
    )
    await d().invoke('telemetry.setEnabled', { profile: 'default', on: true })
    await d().invoke('telemetry.setEnabled', { profile: 'default', on: false })
  },
  'telemetry.crash.take': async () => {
    // No renderer went away in this launch: nothing to report, with or without consent.
    expect(await d().invoke('telemetry.crash.take')).toBeNull()
    await d().invoke('telemetry.setEnabled', { profile: 'default', on: true })
    expect(await d().invoke('telemetry.crash.take')).toBeNull()
    await d().invoke('telemetry.setEnabled', { profile: 'default', on: false })
  },
  'telemetry.crash.ack': async () => {
    expect(await d().refused('telemetry.crash.ack', { sent: 'yes' })).toContain('telemetry.crash.ack')
    await d().invoke('telemetry.crash.ack', { sent: true })
  },
})
