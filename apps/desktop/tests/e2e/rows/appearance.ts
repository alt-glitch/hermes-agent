import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

/** Round trips for the window look; its behaviour runs in `appearance.test.ts`. */
export const appearanceRows = (d: () => Driver): Rows => ({
  'appearance.translucency': async () => {
    await d().send('appearance.translucency', {
      intensity: 0,
      fade: 0,
      mode: 'clear',
      material: 'under-window',
      scope: 'sidebar',
    })
    await d().refusedSend('appearance.translucency', {
      intensity: 101,
      fade: 0,
      mode: 'clear',
      material: 'under-window',
      scope: 'sidebar',
    })
  },
})
