import { afterEach, expect, test } from 'bun:test'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: page find highlights inline Markdown in the active pane, wraps and leaves review closed`, async () => {
    const w = await World.create([{ text: 'Amber **leaves** fell. Amber leaves turned red.' }], {
      aux: 'Amber leaves',
    })
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'page-find-' + shell, async () => {
      await sendPrompt(app, shell, 'Write two sentences')
      await app.waitFor(
        "document.querySelector('.response-text')?.innerText.includes('turned red.') && !document.querySelector('[aria-label=Stop]')",
        'reply',
      )
      const chord = async (letter: string, shift = false) => {
        const key = {
          key: letter,
          code: 'Key' + letter.toUpperCase(),
          modifiers: shift ? 10 : 2,
          windowsVirtualKeyCode: letter.toUpperCase().charCodeAt(0),
        }
        await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
        await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      }
      const count = "document.querySelector('.page-find output')?.textContent"
      const focused = "document.querySelector('.page-find input')===document.activeElement"
      await chord('f')
      await app.waitFor(focused, 'Ctrl+F focused find input')
      await app.type('amber leaves')
      await app.waitFor(count + "==='1/2'", 'two matches outside sidebar and title')
      expect(await app.eval("CSS.highlights.get('page-find-all').size")).toBe(2)
      expect(await app.eval("String([...CSS.highlights.get('page-find-active')][0])")).toBe('Amber leaves')
      await app.press('Enter')
      await app.waitFor(count + "==='2/2'", 'next match')
      await chord('g')
      await app.waitFor(
        count + "==='1/2' && !document.querySelector('.workspace-panel')",
        'wrap without opening review',
      )
      await chord('g', true)
      await app.waitFor(count + "==='2/2'", 'previous match')
      await app.eval("document.querySelector('[data-composer-input]').focus()")
      await chord('f')
      await app.waitFor(focused + ' && document.activeElement.selectionEnd===12', 'selected existing query')
      await app.type('nomatch')
      await app.waitFor(count + "==='0/0'", 'no matches')
      await app.press('Escape')
      await app.waitFor(
        "!document.querySelector('.page-find') && !CSS.highlights.has('page-find-all')",
        'highlights cleared',
      )
      await chord('f')
      await app.waitFor(focused, 'reopened find')
      await chord('t')
      await app.waitFor(
        "!document.querySelector('.page-find') && !document.querySelector('.response-text')",
        'closed on tab change',
      )
    })
  }, 120_000)
}
