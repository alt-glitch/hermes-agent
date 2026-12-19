/**
 * Settings > About > Uninstall in the real app and the real backend: main asks the real `hermes
 * uninstall --gui-summary` what is installed. The test's Hermes home has no agent checkout, so only
 * "Uninstall Chat GUI only" is offered (main hides the options that remove an agent that is not
 * there); picking it asks to confirm with what goes, and Cancel goes back without running anything.
 * Running an uninstall quits the app: the main-process E2E (tests/e2e/uninstall.test.ts) covers it.
 */
import { afterEach, beforeEach, expect, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World

beforeEach(async () => {
  world = await World.create([{ text: 'unused' }])
})

afterEach(() => world?.close())

const titles = (window: { eval<T>(expression: string): Promise<T> }): Promise<string[]> =>
  window.eval(`[...document.querySelectorAll('.s-uninstall .s-link-label')].map(e => e.textContent)`)

test('portal: About offers the uninstall that applies here and confirms before running it', async () => {
  const window = await world.launch()
  await guard(world, window, 'uninstall', async () => {
    await window.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell')
    await window.eval("location.hash = '#/settings?tab=about'")
    await window.waitFor("!!document.querySelector('.s-uninstall .s-link-row')", 'the uninstall options')
    expect(
      await window.eval<string>(
        "document.querySelector('.s-uninstall').closest('section')?.textContent ?? ''",
      ),
    ).toContain('Danger zone')
    expect(await titles(window)).toEqual(['Uninstall Chat GUI only'])
    await window.click('.s-uninstall .s-link-row')
    await window.waitFor("!!document.querySelector('.s-uninstall[data-confirm]')", 'the confirm step')
    expect(
      await window.eval<string>("document.querySelector('.s-uninstall[data-confirm]').textContent"),
    ).toContain('This removes the desktop Chat GUI (this app and its data). This can’t be undone.')
    await window.click('.s-uninstall[data-confirm] .s-button[data-tone="ghost"]')
    await window.waitFor("!!document.querySelector('.s-uninstall .s-link-row')", 'the options again')
    expect(await titles(window)).toEqual(['Uninstall Chat GUI only'])
  })
})
