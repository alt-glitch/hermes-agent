/** Resolve links to a canonical name and switch profiles by their display name. */
import { expect, test } from 'bun:test'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World } from './world'

const toggle = '[role="switch"][aria-label="Reasoning Blocks"]'
const profile = (n: number) => 'agent-' + String(n).padStart(2, '0')
const initial = 'display:\n  show_reasoning: true\n'

for (const [count, mode] of [
  [5, 'overflow'],
  [13, 'combobox'],
] as const) {
  test(`portal: settings profile scope guards agent links and switches the config owner (${mode})`, async () => {
    const world = await World.create([{ text: 'unused' }])
    try {
      const directory = (n: number) => join(world.home, 'profiles', profile(n))
      const config = (n: number) => join(directory(n), 'config.yaml')
      for (let i = 1; i <= count; i++) {
        mkdirSync(directory(i), { recursive: true })
        writeFileSync(config(i), initial)
      }
      writeFileSync(join(directory(count), 'profile.yaml'), 'display_name: Research Analyst\n')
      const home = join(world.home, 'config.yaml')
      // Seed the launch migration so a byte comparison covers only the settings edit.
      const original = readFileSync(home, 'utf8') + 'gateway:\n  multiplex_profiles: true\n'
      writeFileSync(home, original)
      const window = await world.launch({ env: { HOME: world.dir } })
      await window.eval('location.hash="#/settings?tab=config:chat&agentProfile=agent-01&connection=local"')
      await window.waitFor(
        `document.querySelector('[data-scope-loud]')?.textContent.includes("agent-01")`,
        'direct agent link',
      )
      await window.waitFor(`!!document.querySelector('[data-scope-mode=${mode}]')`, 'profile chooser')
      await window.click(
        mode === 'overflow' ? '[data-scope-overflow=true]' : '[data-slot=scope-combobox-trigger]',
      )
      await window.waitFor(`!!document.querySelector('.s-scope-search input')`, 'agent search')
      await window.eval("document.querySelector('.s-scope-search input').focus()")
      await window.type('Research Analyst')
      await window.waitFor(
        `document.querySelectorAll('.s-scope-list [role=option]').length===1`,
        'one result',
      )
      await window.press('Enter')
      await window.waitFor(
        `document.querySelector('[data-scope-loud]')?.textContent.includes('Research Analyst')`,
        'new owner',
      )
      await window.waitFor(
        `document.querySelector('${toggle}')?.getAttribute('aria-checked')==='true'`,
        'reasoning enabled',
      )
      await window.click(toggle)
      await until(
        async () => /show_reasoning:\s*false/.test(readFileSync(config(count), 'utf8')) || null,
        15_000,
        'changed the selected profile',
      )
      expect(readFileSync(config(1), 'utf8')).toBe(initial)
      expect(readFileSync(home, 'utf8')).toBe(original)

      await window.click('.sp-tab[aria-selected=false]')
      await window.waitFor("location.hash.includes('page=attachments')", 'another settings tab')
      const hash = await window.eval<string>('location.hash')
      expect(hash).toContain('agentProfile=' + profile(count))
      expect(hash).toContain('connection=local')
      await window.waitFor(
        `document.querySelector('[data-scope-loud]')?.textContent.includes('Research Analyst')`,
        'tab keeps the agent link',
      )

      for (const [query, error] of [
        ['agentProfile=missing', 'missing'],
        ['agentProfile=default&connection=elsewhere', 'another machine'],
      ] as const) {
        await window.eval(`location.hash="#/settings?tab=providers&pview=custom-endpoints&${query}"`)
        await window.waitFor(
          `document.querySelector('.s-scope-error[role=alert]')?.textContent.includes('${error}')`,
          'invalid owner warning',
        )
        expect(await window.eval('!!document.querySelector(".s-ce-form, .s-provider-card")')).toBe(false)
      }
      window.close()
    } finally {
      world.close()
    }
  }, 120_000)
}
