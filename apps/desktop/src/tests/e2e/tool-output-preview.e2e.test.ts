/**
 * A long tool output read back from history comes as main's preview (ff763deed2, HADESK-352): the page
 * asks `tool_preview_chars=2048`, the open tool line shows the first part with "Showing preview (N KB
 * total)" and Show all, and Show all reads the row whole from the chat's server. The live turn showed it
 * whole; a reopened chat used to fetch every tool output whole with each page.
 */

import { afterEach, expect, test } from 'bun:test'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const OUTPUT = `document.querySelector('.work-tool .work-tool-output')?.innerText ?? ''`
const BAR = '[data-slot="tool-output-preview-bar"]'

/** Reload the window (the chat reads its pages again) and open the tool line. Page.reload answers before
 *  the new document loads: the old one carries a mark the new one lacks. */
const reopen = async (window: AppWindow): Promise<void> => {
  await window.eval(`window.beforeReload = true`)
  await window.page.call('Page.reload', {})
  await window.waitFor(`!window.beforeReload && ${has('Counted to six thousand.')}`, 'the answer read back')
  await openTool(window)
}

/** Open the settled turn's fold (drawn with the row) and its tool line. */
const openTool = async (window: AppWindow): Promise<void> => {
  const fold = '.work-fold .scaffold-button'
  await window.waitFor(`!!document.querySelector('${fold}')`, 'the folded work line')
  if (
    await window.eval<boolean>(`document.querySelector('${fold}').getAttribute('aria-expanded') === 'false'`)
  )
    await window.click(fold)
  await window.waitFor(`!!document.querySelector('.work-tool .scaffold-button')`, 'the tool line')
  if (await window.eval<boolean>(`!document.querySelector('.work-tool .work-tool-output')`))
    await window.click('.work-tool .scaffold-button')
  await window.waitFor(`!!document.querySelector('.work-tool .work-tool-output')`, 'the tool output')
}

test('portal: a reopened chat previews a long tool output and Show all reads it whole', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'seq 1 6000' } }] },
      { text: 'Counted to six thousand.' },
    ],
    { aux: 'Counting' },
  )
  world = w
  const window = await w.launch()
  await guard(w, window, 'tool-preview', async () => {
    await sendPrompt(window, 'Count please')
    await window.waitFor(has('Counted to six thousand.'), 'the answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    // Live, the row holds the whole output (~29k characters) and paints main's bounded slice (#52273).
    await openTool(window)
    await window.waitFor(
      `(${OUTPUT}).includes('more characters truncated — use Copy for the full output.')`,
      'the clamp',
    )
    await reopen(window)
    await window.waitFor(`!!document.querySelector('${BAR}')`, 'the preview bar')
    const summary = await window.eval<string>(`document.querySelector('${BAR}').innerText`)
    expect(summary).toMatch(/Showing preview \(\d+(\.\d)? KB total\)/)
    const preview = await window.eval<string>(OUTPUT)
    expect(preview).toContain('"output":"1\\n2\\n3')
    expect(preview).not.toContain('5999')
    await window.click(`${BAR} [data-slot="button"]`)
    await window.waitFor(`!document.querySelector('${BAR}')`, 'the bar to go once the row is whole')
    const whole = await window.eval<string>(OUTPUT)
    // Read whole by the reader's own ask, the row paints far more (main's 512k for an expanded row).
    expect(whole).toContain('5999\\n6000')
    expect(whole).not.toContain('more characters truncated')
    // Closed and opened again, the row stays as read (main keeps the expansion per row).
    await window.click('.work-tool .scaffold-button')
    await window.waitFor(`!document.querySelector('.work-tool .work-tool-output')`, 'the line closed')
    await window.click('.work-tool .scaffold-button')
    await window.waitFor(`!!document.querySelector('.work-tool .work-tool-output')`, 'the line open again')
    expect(await window.eval<string>(OUTPUT)).not.toContain('more characters truncated')

    // Copy on a preview reads the row whole first: the clipboard gets all of it, never the preview.
    await reopen(window)
    await window.waitFor(`!!document.querySelector('${BAR}')`, 'the preview bar again')
    await window.eval(`document.querySelector('.work-tool-copy').click()`)
    await window.waitFor(
      `navigator.clipboard.readText().then(text => text.includes('5999\\\\n6000'))`,
      'the whole output on the clipboard',
    )
    await window.waitFor(`!document.querySelector('${BAR}')`, 'the row whole after the copy read it')
  })
}, 120_000)
