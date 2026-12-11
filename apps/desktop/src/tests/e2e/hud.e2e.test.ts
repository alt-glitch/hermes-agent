/**
 * HUD mode in the real app against the real backend and the fake model, in both shells: open the
 * HUD from the main window on an open chat (it shows that chat), send a prompt from the HUD and
 * see the reply stream in the HUD and land in the main window too, then Exit HUD mode and find the
 * main window back on that chat.
 */

import { afterEach, expect, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { AppWindow, Page, until, World } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const prefs = (shell: string) => (shell === 'classic' ? { [SHELL_KEY]: 'false' } : {})
const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** The app's page targets, with the window title each one shows. */
const pages = async (port: number): Promise<{ title: string; url: string; ws: string }[]> => {
  const response = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(2000) })
  const list: unknown = await response.json()
  if (!Array.isArray(list)) return []
  return list.flatMap(
    (entry: { type?: unknown; title?: unknown; url?: unknown; webSocketDebuggerUrl?: unknown }) =>
      entry.type === 'page' &&
      typeof entry.title === 'string' &&
      typeof entry.url === 'string' &&
      typeof entry.webSocketDebuggerUrl === 'string'
        ? [{ title: entry.title, url: entry.url, ws: entry.webSocketDebuggerUrl }]
        : [],
  )
}

/** The HUD window, once main has opened it. */
const hudWindow = async (port: number): Promise<AppWindow> => {
  const target = await until(
    async () => (await pages(port).catch(() => [])).find(page => page.title === 'Hermes HUD'),
    30_000,
    'the HUD window',
  )
  return new AppWindow(await Page.open(target.ws, target.url), port)
}

/** Click the list row whose title is `title`. */
const openRow = async (window: AppWindow, title: string): Promise<void> => {
  const row = `[...document.querySelectorAll('.portal-chat-row-main, .classic-session-title')].find(b => b.innerText.trim() === ${JSON.stringify(title)})`
  await window.waitFor(`!!(${row})`, `the row ${title}`)
  await window.eval(`(${row}).click()`)
}

/** Enter HUD mode the way each shell offers it: the View menu (portal), the titlebar button (classic). */
const enterHud = async (window: AppWindow, shell: string): Promise<void> => {
  if (shell === 'classic') {
    await window.waitFor(`!!document.querySelector('[aria-label="HUD mode"]')`, 'the HUD mode button')
    await window.click('[aria-label="HUD mode"]')
    return
  }
  const trigger = `document.querySelector('[aria-label="View"]')`
  await window.waitFor(`!!(${trigger})`, 'the View menu')
  await window.eval(`(${trigger}).focus()`)
  await window.press('Enter')
  const item = `[...document.querySelectorAll('[role="menuitem"]')].find(e => e.innerText.trim() === 'HUD mode')`
  await window.waitFor(`!!(${item})`, 'the HUD mode item')
  await window.eval(`(${item}).click()`)
}

for (const shell of SHELLS) {
  test(`${shell}: HUD mode on an open chat: send from the HUD, then back to the main window`, async () => {
    const w = await World.create(
      [
        { text: 'The stored answer.' },
        { text: 'Streamed into the HUD and the main window.', chunk_delay: 0.05 },
      ],
      { aux: 'A titled chat' },
    )
    world = w
    w.seed('What was stored?')
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `hud-${shell}`, async () => {
      await openRow(window, 'What was stored?')
      await window.waitFor(has('The stored answer.'), 'the stored reply')
      const route = await window.eval<string>('location.hash')
      expect(route).toMatch(/^#\/[^/?]+$/)

      await enterHud(window, shell)
      const hud = await hudWindow(window.port)
      try {
        // The HUD is on the chat the main window had open, and the main window stepped aside.
        await hud.waitFor(has('The stored answer.'), 'the chat in the HUD')
        await window.waitFor(`document.visibilityState === 'hidden'`, 'the main window hidden')

        await hud.waitFor(
          `document.activeElement?.getAttribute('aria-label') === 'Message'`,
          'the HUD composer focused',
        )
        await hud.type('Asked from the HUD')
        await hud.press('Enter')
        await hud.waitFor(has('Asked from the HUD'), 'the prompt in the HUD')
        // Streaming: the Stop button shows while the reply arrives, then the whole reply lands.
        await hud.waitFor(`!!document.querySelector('.hud-bar [aria-label="Stop"]')`, 'the HUD busy')
        await hud.waitFor(has('Streamed into the HUD and the main window.'), 'the reply in the HUD')
        await hud.waitFor(`!document.querySelector('.hud-bar [aria-label="Stop"]')`, 'the HUD idle')
        // The main window follows the same chat through the server.
        await window.waitFor(
          has('Streamed into the HUD and the main window.'),
          'the reply in the main window',
        )
        expect(await window.eval<boolean>(has('Asked from the HUD'))).toBe(true)

        await hud.click('[aria-label="Exit HUD mode"]')
        await until(
          async () =>
            !(await pages(window.port).catch(() => [])).some(page => page.title === 'Hermes HUD') || null,
          15_000,
          'the HUD to close',
        )
      } finally {
        hud.close()
      }
      // Back in the main window, on the chat the HUD was on.
      await window.waitFor(`document.visibilityState === 'visible'`, 'the main window back')
      expect(await window.eval<string>('location.hash')).toBe(route)
      await window.waitFor(has('Streamed into the HUD and the main window.'), 'the chat in the main window')
      const sent = w.requests().filter(request => JSON.stringify(request.body).includes('Asked from the HUD'))
      expect(sent.length).toBeGreaterThan(0)
    })
  }, 120_000)
}
