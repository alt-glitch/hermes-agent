import { expect, test } from 'bun:test'
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World } from './world'

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: fallback settings keep private routing and drafts, then recover from a stale edit`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const path = join(world.home, 'config.yaml')
      const read = () => readFileSync(path, 'utf8')
      appendFileSync(
        path,
        `fallback_providers:
  - {provider: lab-a, model: first-local, api_key: fixture-first}
  - {provider: lab-b, model: second-local, api_key: fixture-second, extra_headers: {Authorization: private-placeholder}}
`,
      )
      const prefs = { 'hermes.desktop.agentShell.v1': String(shell === 'portal') }
      const window = await world.launch({ prefs, env: { HOME: world.dir } })
      await window.eval('location.hash="#/settings?tab=config:model"')
      const rows = 'document.querySelectorAll(".s-fallback-row")'
      const down = 'button[aria-label="Move fallback 1 down"]'
      await window.waitFor(`${rows}[0]?.innerText.includes("first-local")`, 'hand-written model')
      const seeded = read()
      await window.click(shell === 'classic' ? '.s-fallback-list .s-add-link' : '.s-add-row')
      await window.waitFor(`${rows}.length===3`, 'unsaved draft')
      expect(read()).toBe(seeded)
      await window.click(down)
      await until(
        async () => read().indexOf('second-local') < read().indexOf('first-local') || null,
        15_000,
        'reordered config',
      )
      await window.waitFor(
        `${rows}.length===3 && ${rows}[0]?.innerText.includes("second-local") && document.querySelector('${down}')?.disabled===false`,
        'draft kept after write',
      )
      const ordered = read()
      expect(ordered).toMatch(/second-local[\s\S]*fixture-second[\s\S]*first-local[\s\S]*fixture-first/)
      expect(ordered).toContain('private-placeholder')
      expect(await window.text('body')).not.toContain('private-placeholder')
      // A concurrent CLI edit must not be replaced even if this window retries.
      const newer = ordered.replace('first-local', 'fresh-from-cli')
      writeFileSync(path, newer)
      await window.click(down)
      await window.waitFor(
        `document.querySelector('.s-note[role=alert]')?.innerText.includes("changed") && ${rows}[1]?.innerText.includes("fresh-from-cli") && document.querySelector('${down}')?.disabled===false`,
        'conflict and fresh list',
      )
      expect(read()).toBe(newer)
      await window.click(down)
      await until(
        async () => read().indexOf('fresh-from-cli') < read().indexOf('second-local') || null,
        15_000,
        'recovered reorder',
      )
      expect(read()).toMatch(/fresh-from-cli[\s\S]*fixture-first[\s\S]*second-local[\s\S]*fixture-second/)
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
