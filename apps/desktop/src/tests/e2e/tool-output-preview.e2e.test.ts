/**
 * A long tool output read back from history comes as main's preview (ff763deed2, HADESK-352): the page
 * asks `tool_preview_chars=2048`, the open tool line shows the first part with "Showing preview (N KB
 * total)" and Show all, and Show all reads the row whole from the chat's server. The live turn showed it
 * whole; a reopened chat used to fetch every tool output whole with each page.
 */

import { afterEach, expect, test } from 'bun:test'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const OUTPUT = `document.querySelector('.work-tool .work-tool-output')?.innerText ?? ''`
const BAR = '[data-slot="tool-output-preview-bar"]'

test('portal: a reopened chat previews a long tool output and Show all reads it whole', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'seq 1 4000' } }] },
      { text: 'Counted to four thousand.' },
    ],
    { aux: 'Counting' },
  )
  world = w
  const window = await w.launch()
  await guard(w, window, 'tool-preview', async () => {
    await sendPrompt(window, 'Count please')
    await window.waitFor(has('Counted to four thousand.'), 'the answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    // Page.reload answers before the new document loads: the old one carries a mark the new one lacks.
    await window.eval(`window.beforeReload = true`)
    await window.page.call('Page.reload', {})
    await window.waitFor(
      `!window.beforeReload && ${has('Counted to four thousand.')}`,
      'the answer read back from history',
    )
    // The settled turn folds its work; the fold draws with the reread row, so wait for it before opening.
    const fold = '.work-fold .scaffold-button'
    await window.waitFor(`!!document.querySelector('${fold}')`, 'the folded work line')
    if (
      await window.eval<boolean>(
        `document.querySelector('${fold}').getAttribute('aria-expanded') === 'false'`,
      )
    )
      await window.click(fold)
    await window.waitFor(`!!document.querySelector('.work-tool .scaffold-button')`, 'the tool line')
    await window.click('.work-tool .scaffold-button')
    await window.waitFor(`!!document.querySelector('${BAR}')`, 'the preview bar')
    const summary = await window.eval<string>(`document.querySelector('${BAR}').innerText`)
    expect(summary).toMatch(/Showing preview \(\d+(\.\d)? KB total\)/)
    const preview = await window.eval<string>(OUTPUT)
    expect(preview).toContain('"output":"1\\n2\\n3')
    expect(preview).not.toContain('3999')
    await window.click(`${BAR} [data-slot="button"]`)
    await window.waitFor(`!document.querySelector('${BAR}')`, 'the bar to go once the row is whole')
    const whole = await window.eval<string>(OUTPUT)
    expect(whole).toContain('3999\\n4000')
  })
}, 120_000)
