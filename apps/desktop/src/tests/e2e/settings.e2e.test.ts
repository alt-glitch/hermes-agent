/** Changes to agent settings and machine preferences survive real Electron relaunches. */
import { afterEach, beforeEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { until, World, type AppWindow } from './world'

let world: World

beforeEach(async () => {
  world = await World.create([{ text: 'Hello from the fake model.' }])
})

afterEach(() => world?.close())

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

test('portal: a saved legacy layout preference migrates without changing other preferences', async () => {
  const keep = 'hermes.desktop.tours.v1'
  const first = await world.launch({ prefs: { [SHELL_KEY]: 'false', [keep]: 'false' } })
  const stored = () => {
    const doc = JSON.parse(readFileSync(join(world.home, 'ui-preferences.json'), 'utf8')) as {
      values: Record<string, string>
    }
    return doc.values
  }
  await run(first, 'portal-migration', async () => {
    expect(await first.waitFor<string>('document.documentElement.dataset.shell', 'initial layout')).toBe(
      'portal',
    )
    await first.eval('location.hash = "#/settings?tab=config:appearance"')
    await first.waitFor("!!document.querySelector('.s-language')", 'appearance settings')
    expect(await first.eval(checked('Redesigned interface'))).toBeUndefined()
    await until(() => stored()[SHELL_KEY] === 'true' || null, 15_000, 'saved layout migration')
    expect(stored()[keep]).toBe('false')
  })
  const second = await world.launch()
  await run(second, 'portal-migration-restart', async () => {
    expect(
      await second.waitFor<string>('document.documentElement.dataset.shell', 'layout after restart'),
    ).toBe('portal')
    expect(stored()).toMatchObject({ [SHELL_KEY]: 'true', [keep]: 'false' })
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
    await choose(second, PERIOD, 'Never')
    await until(() => /auto_archive:\s*false/.test(config()) || null, 15_000, 'auto_archive: false')
  })
  const third = await world.launch()
  await run(third, 'archive-disabled', async () => {
    await third.eval('location.hash = "#/settings?tab=sessions"')
    expect(
      await third.waitFor<string>(`document.querySelector('${PERIOD}')?.innerText.trim()`, 'disabled period'),
    ).toBe('Never')
    expect(config()).toMatch(/auto_archive_days:\s*7\b/)
    await choose(third, PERIOD, 'Custom')
    await third.waitFor("!!document.querySelector('input.s-number')", 'custom archive period')
    await third.eval("document.querySelector('input.s-number').select()")
    await third.type('19')
    await third.press('Enter')
    await third.waitFor(
      `document.querySelector('${PERIOD}')?.innerText.trim() === "After 19 days"`,
      'custom period selected',
    )
    await until(() => /auto_archive_days:\s*19\b/.test(config()) || null, 15_000, 'custom period saved')
  })
}, 180_000)

test('portal: Settings home searches settings and keeps the agent link after dismissing the hint', async () => {
  const first = await world.launch()
  await run(first, 'settings-home', async () => {
    await first.eval('location.hash="#/settings"')
    await first.waitFor("!!document.querySelector('.sp-banner .sp-ghost')", 'scope hint')
    await first.click('.sp-banner .sp-ghost')
    await first.waitFor("!!document.querySelector('.sp-agent-link')", 'agent link replaces the hint')
    await first.click('.sp-search')
    await first.waitFor(`document.activeElement.matches('[role=dialog] [role=combobox]')`, 'settings search')
    await first.type('keyboard shortcuts')
    await first.waitFor(
      `document.querySelector('[role=option][aria-selected=true]')?.innerText.toLowerCase().includes('keyboard shortcuts')`,
      'shortcut settings match',
    )
    await first.press('Enter')
    await first.waitFor("location.hash.includes('tab=keybinds')", 'shortcut settings')
  })
  const second = await world.launch()
  await run(second, 'settings-home-relaunch', async () => {
    await second.eval('location.hash="#/settings"')
    await second.waitFor("!!document.querySelector('.sp-agent-link')", 'persistent agent link')
    expect(await second.eval("!!document.querySelector('.sp-banner')")).toBe(false)
    await second.click('.sp-agent-link')
    await second.waitFor("location.hash.includes('profiles')", 'agent settings')
  })
}, 180_000)

test('portal: a Command Center sessions link lands on Chats; Chats & History manages chats', async () => {
  world.seed('Inventory of umbrellas')
  const window = await world.launch()
  await run(window, 'settings-history', async () => {
    // main's redesign has no Command Center: its sessions panel falls back to Chats.
    await window.eval('location.hash = "#/command-center?section=sessions"')
    await window.waitFor(
      "!location.hash.includes('command-center') && !!document.querySelector('.portal-chats-panel')",
      'Chats',
    )
    await window.eval('location.hash = "#/settings?tab=sessions&page=history"')
    await window.waitFor(
      "document.querySelector('.s-history-session-open')?.innerText.includes('Inventory of umbrellas')",
      'saved chat',
    )
    await window.click('.s-history-session-tools [aria-label="Pin chat"]')
    await window.waitFor(
      `!!document.querySelector('.s-history-session-tools [aria-label="Unpin chat"]')`,
      'chat pinned',
    )
    await window.eval("document.querySelector('.s-history input').focus()")
    await window.type('missing-umbrella-stand')
    await window.waitFor("!document.querySelector('.s-history-session-open')", 'search hides unmatched chats')
    await window.eval("document.querySelector('.s-history input').select()")
    await window.type('umbrellas')
    await window.waitFor("!!document.querySelector('.s-history-session-open')", 'search finds saved chat')
    await window.click('.s-history-session-open')
    await window.waitFor(
      "!location.hash.includes('command-center') && document.body.innerText.includes('Hello from the fake model.')",
      'saved chat open',
    )
  })
}, 180_000)

test('portal: Advanced and Shortcuts search across sections and reveal fixed shortcuts', async () => {
  const window = await world.launch()
  await run(window, 'settings-search', async () => {
    const field = '.sp-body [data-slot=settings-page-search] input'
    const search = async (query: string) => {
      await window.waitFor(`!!document.querySelector('${field}')`, 'local settings search')
      await window.eval(`document.querySelector('${field}').select()`)
      await window.type(query)
    }
    await window.waitFor("!!document.querySelector('.portal-shell')", 'Portal ready', 60000)
    await window.eval('location.hash = "#/settings?tab=config:advanced"')
    await search('docker image')
    await window.waitFor(
      "document.querySelector('.s-advanced .s-row-title')?.innerText === 'Docker Image'",
      'terminal settings match from Desktop',
    )
    expect(await window.eval("document.querySelectorAll('.s-advanced .s-row').length")).toBe(1)
    await search('impossible setting name')
    await window.waitFor(
      "document.querySelector('.s-advanced-empty')?.checkVisibility()",
      'empty search message',
    )
    await window.eval('location.hash = "#/settings?tab=keybinds"')
    await window.waitFor("!!document.querySelector('.s-bind-row')", 'bindings')
    await search('reference files')
    await window.waitFor(
      "document.querySelector('.s-bind-fixed .s-bind-keys')?.innerText === '@'",
      'fixed composer shortcut',
    )
    expect(await window.eval("!!document.querySelector('button.s-bind-keys')")).toBe(false)
    await search('Ctrl+K')
    await window.waitFor(
      "document.querySelector('.s-bind-label')?.innerText === 'Open command palette'",
      'shortcut chord match',
    )
  })
}, 180_000)

test('portal: settings search and controls stay aligned when the window is resized', async () => {
  const app = await world.launch()
  await run(app, 'settings-responsive', async () => {
    await app.eval("location.hash='#/settings'")
    await app.waitFor("!!document.querySelector('.sp-home')", 'settings home')
    for (const width of [768, 1280, 1600]) {
      await app.page.call('Emulation.setDeviceMetricsOverride', {
        width,
        height: 800,
        deviceScaleFactor: 1,
        mobile: false,
      })
      await app.waitFor(`innerWidth===${width}`, 'resized settings')
      const geometry = await app.eval<{
        header: number
        body: number
        side: number
        searchRight: number
        overflow: number
      }>(`(()=>{
        const rect=selector=>document.querySelector(selector).getBoundingClientRect()
        const scroll=document.querySelector('.sp-scroll')
        return {
          header:rect('.sp-header-inner').width, body:rect('.sp-home').width,
          side:rect('.sp-header-inner').left-rect('.sp-home').left,
          searchRight:rect('.sp-search').right, overflow:scroll.scrollWidth-scroll.clientWidth
        }
      })()`)
      expect(geometry.header).toBe(geometry.body)
      expect(geometry.side).toBe(0)
      expect(geometry.body).toBeGreaterThan(400)
      expect(geometry.searchRight).toBeLessThan(width)
      expect(geometry.overflow).toBe(0)
    }
  })
}, 120_000)

const tutorials = 'hermes.desktop.tutorials.lifetime.v1'
const tips = 'hermes.desktop.tips.rotation.v1'
const tours = 'hermes.desktop.tours.v1'
const guidance = 'Tips & guided tours'
const guideConfig = () => readFileSync(join(world.home, 'config.yaml'), 'utf8')
const guideState = (value: boolean) =>
  until(
    async () => {
      const text = guideConfig()
      return (text.includes('in_app_tips: ' + value) && text.includes('in_app_tours: ' + value)) || null
    },
    15_000,
    'the agent guidance settings to match the desktop',
  )

test('portal: one guidance switch controls tips and tours without writing untouched defaults', async () => {
  const app = await world.launch()
  await run(app, 'tutorial-choice', async () => {
    await app.eval("location.hash='#/settings?tab=config:appearance&setting=appearance.tips'")
    await app.waitFor(`${checked(guidance)}==='true'`, 'tips and tours enabled')
    expect(guideConfig()).not.toMatch(/in_app_(tips|tours)/)
    await app.click(SWITCH(guidance))
    await app.waitFor(`${checked(guidance)}==='false'`, 'both disabled')
    await guideState(false)
    expect(await app.eval(checked('Guided Tours'))).toBeUndefined()
    expect(await app.eval(checked('In-App Tips'))).toBeUndefined()
  })
}, 120_000)

test('portal: expiration disables guidance once and keeps a later manual choice', async () => {
  const app = await world.launch({
    prefs: {
      [tutorials]: JSON.stringify({ startedAt: 1, autoDisabled: false }),
      [tips]: 'true',
      [tours]: 'true',
    },
  })
  await run(app, 'tutorial-expiry', async () => {
    await app.eval("location.hash='#/settings?tab=config:appearance&setting=appearance.tours'")
    await app.waitFor(`${checked(guidance)}==='false'`, 'expired once')
    await guideState(false)
    await app.click(SWITCH(guidance))
    await app.waitFor(`${checked(guidance)}==='true'`, 'manually enabled')
    await guideState(true)
  })
  const second = await world.launch()
  await run(second, 'tutorial-restart', async () => {
    await second.eval("location.hash='#/settings?tab=config:appearance'")
    await second.waitFor(`${checked(guidance)}==='true'`, 'manual choice survives restart')
    await guideState(true)
  })
}, 180_000)
