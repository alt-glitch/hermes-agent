import { expect } from 'bun:test'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

/** Round trips for the window look; its behaviour runs in `appearance.test.ts`. */
export const appearanceRows = (d: () => Driver): Rows => ({
  // Valid search and install use a scripted gallery in the renderer's Marketplace test.
  'appearance.searchThemes': async () => {
    expect(await d().refused('appearance.searchThemes', { query: 'x'.repeat(257) })).toContain('query')
  },
  'appearance.fetchTheme': async () => {
    expect(await d().refused('appearance.fetchTheme', { id: 'https://invalid.example/extension' })).toContain(
      'id',
    )
  },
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
