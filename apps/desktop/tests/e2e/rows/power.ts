import { expect } from 'bun:test'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { until } from '../harness.ts'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

interface PowerState {
  onBattery: boolean
  idleSeconds: number | null
  locked: boolean
  seq: number
}

export const powerRows = (d: () => Driver): Rows => ({
  'power.state': async () => {
    const state = await d().invoke<PowerState>('power.state')
    expect(state.seq).toBeGreaterThan(0)
    expect(state.onBattery).toBe(false)
    // Linux's idle clock is not trusted (keep-awake resets it under X11).
    expect(state.idleSeconds).toBeNull()
  },
  'power.changed': async () => {
    // Sampled once at ready and pushed before the page subscribed; later changes need a battery.
  },
  'power.resumed': async () => {
    // Needs a suspend and resume of the machine.
  },
  'power.keepAwakeOffer': async () => {
    // Needs a real idle sleep: tests/property/sleep-offer.test.ts drives the rule.
  },
  'power.keepAwakeOffered': async () => {
    // The window showed the offer: stored for good, beside the mode, as main writes it.
    await d().send('power.keepAwakeOffered')
    const file = join(d().app.userData, 'keep-awake.json')
    await until(
      () => (existsSync(file) && JSON.parse(readFileSync(file, 'utf8')).offered === true ? true : null),
      5000,
      'the offer stored',
    )
  },
})
