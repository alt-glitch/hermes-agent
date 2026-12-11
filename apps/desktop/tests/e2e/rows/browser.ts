import { expect } from 'bun:test'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

export const browserRows = (d: () => Driver): Rows => ({
  'browser.navigate': async () => {
    // Needs a real mouse button on the display: browser.test.ts.
  },
  'browser.capture': async () => {
    // Capturing a real guest: browser.test.ts. A page that is no guest of this window is refused.
    expect(await d().refused('browser.capture', { guest: 2 ** 31 - 1 })).toContain('not in this window')
    expect(
      await d().refused('browser.capture', { guest: 1, rect: { x: -1, y: 0, width: 1, height: 1 } }),
    ).toContain('rect.x')
  },
})
