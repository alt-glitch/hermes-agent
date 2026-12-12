/**
 * HUD mode in the real app against the real backend and the fake model, in Portal: open the
 * HUD from the main window on an open chat (it shows that chat), send a prompt from the HUD and
 * see the reply stream in the HUD and land in the main window too, then Exit HUD mode and find the
 * main window back on that chat.
 */

import { afterEach, expect, test } from 'bun:test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { dropFile } from './flows.e2e.test'
import { AppWindow, Page, until, World } from './world'
import { candidateKeys } from './fixture/candidates'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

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
  const row = `[...document.querySelectorAll('.portal-chat-row-main')].find(b => b.innerText.trim() === ${JSON.stringify(title)})`
  await window.waitFor(`!!(${row})`, `the row ${title}`)
  await window.eval(`(${row}).click()`)
}

/** Enter HUD mode from the View menu. */
const enterHud = async (window: AppWindow): Promise<void> => {
  const trigger = `document.querySelector('[aria-label="View"]')`
  await window.waitFor(`!!(${trigger})`, 'the View menu')
  await window.eval(`(${trigger}).focus()`)
  await window.press('Enter')
  const item = `[...document.querySelectorAll('[role="menuitem"]')].find(e => e.innerText.trim() === 'HUD mode')`
  await window.waitFor(`!!(${item})`, 'the HUD mode item')
  await window.eval(`(${item}).click()`)
}

test(`portal: HUD mode on an open chat: send from the HUD, then back to the main window`, async () => {
  const w = await World.create(
    [
      { text: 'The stored answer.' },
      { text: 'Streamed into the HUD and the main window.', chunk_delay: 0.05 },
    ],
    { aux: 'A titled chat' },
  )
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `hud-portal`, async () => {
    await openRow(window, 'What was stored?')
    await window.waitFor(has('The stored answer.'), 'the stored reply')
    const route = await window.eval<string>('location.hash')
    expect(route).toMatch(/^#\/[^/?]+$/)
    const file = join(w.dir, 'hud-notes.txt')
    writeFileSync(file, 'HUD notes')
    await window.eval('document.querySelector("[data-composer-input]").focus()')
    await window.type('Unsent main window draft')

    await enterHud(window)
    const hud = await hudWindow(window.port)
    try {
      // The HUD is on the chat the main window had open, and the main window stepped aside.
      await hud.waitFor(has('The stored answer.'), 'the chat in the HUD')
      await window.waitFor(`document.visibilityState === 'hidden'`, 'the main window hidden')

      await hud.waitFor(
        `document.activeElement?.getAttribute('aria-label') === 'Message'`,
        'the HUD composer focused',
      )
      await dropFile(hud, file)
      await hud.eval('document.querySelector("[data-composer-input]").focus()')
      await hud.type('Asked from the HUD')
      expect(await hud.eval(candidateKeys('Enter'))).toEqual([true, true, true])
      expect(await hud.eval('document.activeElement.textContent')).toBe('Asked from the HUD')
      await hud.press('Enter')
      await hud.waitFor(has('Asked from the HUD'), 'the prompt in the HUD')
      // Streaming: the Stop button shows while the reply arrives, then the whole reply lands.
      await hud.waitFor(`!!document.querySelector('.hud-bar [aria-label="Stop"]')`, 'the HUD busy')
      await hud.waitFor(has('Streamed into the HUD and the main window.'), 'the reply in the HUD')
      await hud.waitFor(`!document.querySelector('.hud-bar [aria-label="Stop"]')`, 'the HUD idle')
      // The main window follows the same chat through the server.
      await window.waitFor(has('Streamed into the HUD and the main window.'), 'the reply in the main window')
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
    await window.waitFor(
      `document.querySelector('button.prompt-attachment')?.textContent.includes('hud-notes.txt')`,
      'the sent HUD attachment in the original chat',
    )
    expect(await window.text('[data-composer-input]')).toContain('Unsent main window draft')
    expect(await window.eval('!!document.querySelector(".composer-attachment")')).toBe(false)
    const sent = w.requests().filter(request => JSON.stringify(request.body).includes('Asked from the HUD'))
    expect(sent.length).toBeGreaterThan(0)
    expect(JSON.stringify(sent)).not.toContain('Unsent main window draft')
  })
}, 120_000)
