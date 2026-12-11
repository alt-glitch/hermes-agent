import { expect } from 'bun:test'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

/** The install itself runs in `first-run.test.ts`, on an app with no Hermes installed. */
export const runtimeRows = (d: () => Driver): Rows => ({
  'runtime.status': async () => {
    expect(await d().invoke('runtime.status')).toEqual({ state: 'idle' })
  },
  'runtime.cancel': async () => {
    await d().send('runtime.cancel')
    await d().refusedSend('runtime.cancel', { now: true })
  },
  'runtime.install': async () => {
    // Covered by first-run.test.ts.
  },
  'runtime.repair': async () => {
    // Covered by first-run.test.ts.
  },
  'runtime.changed': async () => {
    // Covered by first-run.test.ts.
  },
  'runtime.line': async () => {
    // Covered by first-run.test.ts.
  },
})
