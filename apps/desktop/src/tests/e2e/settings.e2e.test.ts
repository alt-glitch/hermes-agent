/**
 * Settings in the real app, in both shells: open settings the way a user does, change a value,
 * and find it changed after the app is started again. The portal test changes an agent setting
 * (Chat › Reasoning Blocks, `display.show_reasoning` in config.yaml through `config.set`); the
 * classic test changes a machine preference (Appearance › Redesigned interface, written by main
 * to `ui-preferences.json`), which switches the shell in place and on the next start. Chats &
 * History's auto-archive (`sessions.auto_archive` and `sessions.auto_archive_days`) is changed in
 * both shells: the portal's period select and the classic switch.
 */

import { afterAll, beforeAll, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World, type AppWindow } from './world'

let world: World

beforeAll(async () => {
  world = await World.create([{ text: 'Hello from the fake model.' }])
})

afterAll(() => world?.close())

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

const run = async (window: AppWindow, name: string, body: () => Promise<void>): Promise<void> => {
  try {
    await body()
  } catch (error) {
    await window.screenshot(`${world.dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${world.output.slice(-3000)}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

const SWITCH = (name: string): string => `[role="switch"][aria-label=${JSON.stringify(name)}]`
const checked = (name: string): string =>
  `document.querySelector(${JSON.stringify(SWITCH(name))})?.getAttribute('aria-checked')`

test('portal: a chat setting changed in settings is saved to the agent and still set after a restart', async () => {
  const first = await world.launch()
  await run(first, 'portal-change', async () => {
    await first.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell')
    await first.waitFor(`!!document.querySelector('button[aria-label="Settings"]')`, 'the Settings button')
    await first.click('button[aria-label="Settings"]')
    await first.waitFor('document.querySelector("main h1")?.textContent === "Settings"', 'the settings home')
    await first.eval('location.hash = "#/settings?tab=config:chat"')
    expect(await first.waitFor<string>(checked('Reasoning Blocks'), 'the Reasoning Blocks switch')).toBe(
      'true',
    )
    await first.click(SWITCH('Reasoning Blocks'))
    await first.waitFor(`${checked('Reasoning Blocks')} === "false"`, 'the switch off')
    // The switch moves at once; the write reaches config.yaml through the backend.
    await until(
      async () =>
        /show_reasoning:\s*false/.test(readFileSync(join(world.home, 'config.yaml'), 'utf8')) || null,
      15_000,
      'display.show_reasoning: false in config.yaml',
    )
  })

  const second = await world.launch()
  await run(second, 'portal-restart', async () => {
    await second.eval('location.hash = "#/settings?tab=config:chat"')
    expect(await second.waitFor<string>(checked('Reasoning Blocks'), 'the switch after a restart')).toBe(
      'false',
    )
  })
}, 180_000)

test('classic: switching to the redesigned interface in settings changes the shell and survives a restart', async () => {
  const first = await world.launch({ prefs: { [SHELL_KEY]: 'false' } })
  await run(first, 'classic-change', async () => {
    await first.waitFor('document.documentElement.dataset.shell === "classic"', 'the classic shell')
    await first.waitFor(
      `!!document.querySelector('button[aria-label="Open settings"]')`,
      'the settings button',
    )
    await first.click('button[aria-label="Open settings"]')
    await first.waitFor(
      'document.querySelector("aside")?.innerText.includes("Appearance")',
      'the settings nav',
    )
    await first.eval(
      '[...document.querySelectorAll("aside button")].find(b => b.innerText.trim() === "Appearance")?.click()',
    )
    expect(await first.waitFor<string>(checked('Redesigned interface'), 'the shell switch')).toBe('false')
    await first.click(SWITCH('Redesigned interface'))
    await first.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell in place')
  })
  const stored = (): string | undefined => {
    try {
      const doc = JSON.parse(readFileSync(join(world.home, 'ui-preferences.json'), 'utf8')) as {
        values: Record<string, string>
      }
      return doc.values[SHELL_KEY]
    } catch {
      return undefined
    }
  }
  await until(async () => stored() === 'true' || null, 15_000, 'the shell preference on disk')

  const second = await world.launch()
  await run(second, 'classic-restart', async () => {
    expect(
      await second.waitFor<string>('document.documentElement.dataset.shell', 'the shell after a restart'),
    ).toBe('portal')
  })
}, 180_000)

const config = (): string => readFileSync(join(world.home, 'config.yaml'), 'utf8')

/** Radix opens a select from the keyboard, and picks the focused option on Enter. */
const choose = async (window: AppWindow, trigger: string, option: string): Promise<void> => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(trigger)})`, `the select ${trigger}`)
  await window.eval(`document.querySelector(${JSON.stringify(trigger)}).focus()`)
  await window.press('Enter')
  const item = `[...document.querySelectorAll('[role="option"]')].find(e => e.innerText.trim() === ${JSON.stringify(option)})`
  await window.waitFor(`!!(${item})`, `the option ${option}`)
  await window.eval(`(${item}).focus()`)
  await window.press('Enter')
}

const PERIOD = '[role="combobox"][aria-label="Archive after"]'

test('portal: the auto-archive period chosen in Chats & History is saved to the agent and kept after a restart', async () => {
  const first = await world.launch()
  await run(first, 'archive-change', async () => {
    await first.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell')
    await first.eval('location.hash = "#/settings?tab=sessions"')
    expect(
      await first.waitFor<string>(`document.querySelector('${PERIOD}')?.innerText.trim()`, 'the period'),
    ).toBe('Never')
    await choose(first, PERIOD, 'After 7 days')
    await until(
      async () =>
        (/auto_archive:\s*true/.test(config()) && /auto_archive_days:\s*7\b/.test(config())) || null,
      15_000,
      'sessions.auto_archive: true and auto_archive_days: 7 in config.yaml',
    )
  })

  const second = await world.launch()
  await run(second, 'archive-restart', async () => {
    await second.eval('location.hash = "#/settings?tab=sessions"')
    await second.waitFor(
      `document.querySelector('${PERIOD}')?.innerText.trim() === "After 7 days"`,
      'the period after a restart',
    )
  })
}, 180_000)

test('classic: turning auto-archive off in Chats & History is saved and kept after a restart', async () => {
  const first = await world.launch({ prefs: { [SHELL_KEY]: 'false' } })
  await run(first, 'archive-classic-change', async () => {
    await first.waitFor('document.documentElement.dataset.shell === "classic"', 'the classic shell')
    await first.eval('location.hash = "#/settings?tab=sessions"')
    expect(await first.waitFor<string>(checked('Auto-archive stale chats'), 'the auto-archive switch')).toBe(
      'true',
    )
    expect(
      await first.waitFor<string>(
        `document.querySelector('[aria-label="Archive after"]')?.value`,
        'the days',
      ),
    ).toBe('7')
    await first.click(SWITCH('Auto-archive stale chats'))
    await until(async () => /auto_archive:\s*false/.test(config()) || null, 15_000, 'auto_archive: false')
  })

  const second = await world.launch({ prefs: { [SHELL_KEY]: 'false' } })
  await run(second, 'archive-classic-restart', async () => {
    await second.eval('location.hash = "#/settings?tab=sessions"')
    expect(
      await second.waitFor<string>(checked('Auto-archive stale chats'), 'the switch after a restart'),
    ).toBe('false')
  })
}, 180_000)
