import { expect } from 'bun:test'
import { createHash } from 'node:crypto'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// The crash record lives in userData as JSON, each entry tagged with a hash of its profile; a
// record written there is what a renderer crash in a collecting window leaves behind.
const CRASH_FILE = 'renderer-crash-pending.json'
const tag = (profile: string): string => createHash('sha256').update(profile).digest('hex').slice(0, 16)
const crashFile = (d: Driver): string => join(d.app.userData, CRASH_FILE)
const recorded = (d: Driver): unknown =>
  existsSync(crashFile(d)) ? JSON.parse(readFileSync(crashFile(d), 'utf8')) : null

export const telemetryRows = (driver: () => Driver): Rows => ({
  'telemetry.startup.claim': async () => {
    const d = driver()
    // The test renderer never claims, so the first claim is this launch's and every later one is null.
    const elapsed = await d.invoke<number | null>('telemetry.startup.claim')
    expect(typeof elapsed).toBe('number')
    expect(elapsed).toBeGreaterThanOrEqual(0)
    expect(await d.invoke('telemetry.startup.claim')).toBeNull()
  },
  'telemetry.setEnabled': async () => {
    const d = driver()
    expect(await d.refused('telemetry.setEnabled', { profile: '../x', on: true })).toContain('profile')
    expect(await d.refused('telemetry.setEnabled', { profile: 'alpha', on: 'yes' })).toContain(
      'telemetry.setEnabled',
    )
    writeFileSync(crashFile(d), JSON.stringify([{ profile: tag('alpha'), reason: 'oom' }]))
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: true })
    // Turning a profile off drops its records.
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: false })
    expect(recorded(d)).toEqual([])
  },
  'telemetry.crash.take': async () => {
    const d = driver()
    writeFileSync(
      crashFile(d),
      JSON.stringify([
        { profile: tag('alpha'), reason: 'crash' },
        { profile: tag('beta'), reason: 'killed' },
      ]),
    )
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: false })
    // A window whose profile does not collect drains nothing.
    expect(await d.invoke('telemetry.crash.take')).toBeNull()
    writeFileSync(
      crashFile(d),
      JSON.stringify([
        { profile: tag('alpha'), reason: 'crash' },
        { profile: tag('beta'), reason: 'killed' },
      ]),
    )
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: true })
    expect(await d.invoke('telemetry.crash.take')).toEqual({ reasons: ['crash'] })
    await d.invoke('telemetry.crash.ack', { sent: false })
  },
  'telemetry.crash.ack': async () => {
    const d = driver()
    expect(await d.refused('telemetry.crash.ack', { sent: 1 })).toContain('telemetry.crash.ack')
    writeFileSync(
      crashFile(d),
      JSON.stringify([
        { profile: tag('alpha'), reason: 'crash' },
        { profile: tag('beta'), reason: 'killed' },
      ]),
    )
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: true })
    expect(await d.invoke('telemetry.crash.take')).toEqual({ reasons: ['crash'] })
    // Not sent keeps the records for the next attach; sent drops only this profile's taken ones.
    await d.invoke('telemetry.crash.ack', { sent: false })
    expect(await d.invoke('telemetry.crash.take')).toEqual({ reasons: ['crash'] })
    await d.invoke('telemetry.crash.ack', { sent: true })
    expect(recorded(d)).toEqual([{ profile: tag('beta'), reason: 'killed' }])
    await d.invoke('telemetry.setEnabled', { profile: 'alpha', on: false })
  },
})
