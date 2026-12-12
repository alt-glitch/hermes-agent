/** A roster click is a permanent chat. A regular conversation with the same profile stays separate. */
import { afterEach, expect, test } from 'bun:test'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const click = async (window: AppWindow, selector: string) => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, selector)
  await window.click(selector)
}

for (const shell of ['portal', 'classic'] as const) {
  const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
  const open = async (window: AppWindow) => {
    if (shell === 'classic') await click(window, '.classic-sidebar-tab:nth-child(2)')
    await click(window, shell === 'classic' ? '.bot-row-open' : '.portal-agent-card-main')
    return window.waitFor<string>('location.hash.startsWith("#/local-") && location.hash', 'the agent chat')
  }

  test(`${shell}: Bot Chat survives a newer side chat and restart`, async () => {
    const w = await World.create([{ text: 'Permanent answer.' }, { text: 'Separate answer.' }], {
      aux: 'Other chat',
    })
    world = w
    const first = await w.launch({ prefs })
    let route = ''
    await guard(w, first, 'bots-first-' + shell, async () => {
      route = await open(first)
      expect(w.requests().length).toBe(0)
      await sendPrompt(first, shell, 'A permanent question')
      await first.waitFor("document.body.innerText.includes('Permanent answer.')", 'the agent reply')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
      await click(
        first,
        shell === 'classic' ? '.bot-row > button:last-child' : '.portal-agent-card-action:has(.codicon-add)',
      )
      await first.waitFor('location.hash === "#/"', 'new chat')
      await sendPrompt(first, shell, 'Another question')
      await first.waitFor("document.body.innerText.includes('Separate answer.')", 'the side reply')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the side turn to end')
    })
    const second = await w.launch({ prefs })
    await guard(w, second, 'bots-reopen-' + shell, async () => {
      expect(await open(second)).toBe(route)
      await second.waitFor("document.body.innerText.includes('Permanent answer.')", 'the stored reply')
      expect(await second.text('.response-text')).toContain('Permanent answer.')
      expect(w.requests().filter(request => request.body['tools'])).toHaveLength(2)
    })
  }, 120_000)
}
