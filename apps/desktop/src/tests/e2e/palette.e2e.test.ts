/**
 * The command palette and the keyboard, in the real app against the real backend, in Portal:
 * Ctrl+K opens the palette, typing a chat's title and Enter opens that chat, a command row does
 * what it says (Keyboard shortcuts opens that settings page), and Ctrl+N from an open chat starts
 * an empty one with the keyboard in its composer. In the portal, "New chat in" starts the chat
 * with the agent picked.
 */

import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { vsix } from '../../../tests/integration/fixtures/themes'
import { SETTING_FIELDS } from '../../settings/targets'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const PALETTE = `document.querySelector('[role="dialog"] [role="combobox"]')`

/** Ctrl plus a letter, as the keyboard sends it (DevTools modifier bit 2 is Ctrl). */
const chord = async (window: AppWindow, letter: string): Promise<void> => {
  const key = letter.toLowerCase()
  const base = {
    key,
    code: `Key${letter.toUpperCase()}`,
    windowsVirtualKeyCode: letter.toUpperCase().charCodeAt(0),
    modifiers: 2,
  }
  await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
  await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const openPalette = async (window: AppWindow): Promise<void> => {
  await chord(window, 'K')
  await window.waitFor(`document.activeElement === ${PALETTE}`, 'the palette, its field focused')
}

/** The highlighted row's text. */
const highlighted = `document.querySelector('[role="option"][aria-selected="true"]')?.innerText ?? ''`

test(`portal: Ctrl+K finds a chat by its title and opens it`, async () => {
  const w = await World.create([{ text: 'The stored answer.' }])
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `palette-chat-portal`, async () => {
    await window.waitFor(has('What was stored?'), 'the chat in the list')
    await openPalette(window)
    await window.type('what was stored')
    await window.waitFor(`(${highlighted}).includes('What was stored?')`, 'the chat as the best match')
    await window.press('Enter')
    await window.waitFor(`!${PALETTE}`, 'the palette to close')
    await window.waitFor(has('The stored answer.'), 'the chat open, its stored answer shown')
    await window.waitFor(`location.hash.length > 2`, 'the route naming the chat')
  })
}, 120_000)

test(`portal: a palette command does what it says`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const window = await w.launch()
  await guard(w, window, `palette-command-portal`, async () => {
    await window.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the app, its composer drawn')
    await openPalette(window)
    await window.type('keyboard shortcuts')
    await window.waitFor(`(${highlighted}).startsWith('Keyboard shortcuts')`, 'the row as the best match')
    await window.press('Enter')
    await window.waitFor(`location.hash.includes('tab=keybinds')`, 'the shortcuts settings page')
    // Escape closes the palette without running anything.
    await openPalette(window)
    await window.press('Escape')
    await window.waitFor(`!${PALETTE}`, 'the palette to close on Escape')
    await window.waitFor(`location.hash.includes('tab=keybinds')`, 'still on the shortcuts page')
  })
}, 120_000)

test(`portal: Ctrl+N from an open chat starts an empty one`, async () => {
  const w = await World.create([{ text: 'The stored answer.' }])
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `new-chat-portal`, async () => {
    const row = `[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'What was stored?')`
    await window.waitFor(`!!(${row})`, 'the chat row')
    await window.eval(`(${row}).click()`)
    await window.waitFor(has('The stored answer.'), 'the chat open')
    await chord(window, 'N')
    await window.waitFor(`location.hash === '#/' || location.hash === ''`, 'the new-chat route')
    await window.waitFor(`!document.body.innerText.includes('The stored answer.')`, 'the old chat gone')
    await window.waitFor(
      `document.activeElement?.hasAttribute('data-composer-input') && (document.activeElement.value ?? document.activeElement.textContent) === ''`,
      'an empty composer with the keyboard',
    )
  })
}, 120_000)

test('portal: New chat in another agent starts the chat with that agent', async () => {
  const w = await World.create([{ text: 'Research answers.' }])
  world = w
  const made = spawnSync(HERMES, ['profile', 'create', 'research', '--clone'], {
    env: { ...process.env, HERMES_HOME: w.home },
    cwd: w.home,
    encoding: 'utf8',
    timeout: 60_000,
  })
  if (made.status !== 0) throw new Error(`profile create failed: ${made.stderr}`)
  const window = await w.launch()
  await guard(w, window, 'new-chat-in', async () => {
    const trigger = `document.querySelector('[role="combobox"][aria-label^="New chat in"]')`
    await window.waitFor(
      `!!document.querySelector('[role="group"][aria-label^="Research"]')`,
      'the Research agent',
    )
    await window.eval(`(${trigger}).focus()`)
    await window.press('Enter')
    const option = `[...document.querySelectorAll('[role="option"]')].find(o => o.getAttribute('aria-label')?.startsWith('Research'))`
    await window.waitFor(`!!(${option})`, 'the Research option')
    await window.eval(`(${option}).focus()`)
    await window.press('Enter')
    await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the picker to close')
    await window.waitFor(
      `(${trigger})?.getAttribute('aria-label').includes('Research')`,
      'the picker naming Research',
    )
    await sendPrompt(window, 'Ask the research agent')
    await window.waitFor(`location.hash.includes('profile=research')`, 'the chat owned by Research')
    await window.waitFor(
      `document.querySelector('[role="group"][aria-label^="Research"]')?.innerText.includes('Ask the research agent')`,
      'the chat listed under Research',
    )
  })
}, 120_000)

test('portal: the palette takes familiar names to their new destinations', async () => {
  const w = await World.create([])
  world = w
  const window = await w.launch()
  await guard(w, window, 'palette-renames', async () => {
    await window.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    await openPalette(window)
    await window.type('scheduled jobs')
    await window.waitFor(
      `(${highlighted}).startsWith('Routines') && (${highlighted}).includes('Formerly Cron jobs')`,
      'Routines offered first',
    )
    await window.press('Enter')
    await window.waitFor("!!document.querySelector('.routines-new')", 'the Routines page')
    await openPalette(window)
    await window.type('sessions')
    await window.waitFor(
      `(${highlighted}).startsWith('Chats') && (${highlighted}).includes('Formerly Sessions')`,
      'Chats offered first',
    )
    await window.press('Enter')
    await window.waitFor(
      "!!document.querySelector('[data-composer-input]') && !!document.querySelector('.portal-chat-search, [data-open-chat-search]')",
      'back to Chats',
    )
  })
})

const saved = (key: string) =>
  `window.hermes.invoke("prefs.read").then(({values})=>values["hermes-desktop-${key}"] ?? null)`

const drill = async (app: AppWindow, query: string, first: string) => {
  await app.type(query)
  await app.waitFor(`(${highlighted}).startsWith(${JSON.stringify(query)})`, query)
  await app.press('Enter')
  await app.waitFor(
    `document.activeElement === ${PALETTE} && ${PALETTE}.value === '' && document.querySelector('[role=dialog]')?.innerText.includes(${JSON.stringify(first)})`,
    'nested choices for ' + query,
  )
}

test('portal: palette previews never save until a theme or mode is chosen', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch({ prefs: { 'hermes-desktop-mode-v1': 'light' } })
  await guard(w, app, 'palette-preview', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    const paint = "document.documentElement.style.getPropertyValue('--theme-background-seed').toLowerCase()"
    await openPalette(app)
    await drill(app, 'Change theme', 'Catppuccin')
    await app.type('catppuccin')
    await app.waitFor(`${paint} === '#eff1f5'`, 'a temporary Catppuccin preview')
    expect(await app.eval(saved('theme-v2'))).toBeNull()
    await app.press('Escape')
    await app.waitFor(
      `document.activeElement === ${PALETTE} && ${paint} === ''`,
      'back to palette and original skin',
    )
    await drill(app, 'Change theme', 'Catppuccin')
    await app.type('catppuccin')
    await app.waitFor(`(${highlighted}).startsWith("Catppuccin")`, 'the selected skin')
    await app.press('Enter')
    await app.waitFor(
      `${PALETTE} && ${paint} === '#eff1f5' && document.querySelector('[role=option][aria-current=true]')?.innerText.includes('Catppuccin')`,
      'theme choice stays open',
    )
    expect(await app.eval(saved('theme-v2'))).toBe('catppuccin')
    await app.press('Escape')
    await app.waitFor(
      `document.activeElement === ${PALETTE} && ${PALETTE}.value === '' && ${paint} === '#eff1f5'`,
      'saved skin on the root page',
    )
    await drill(app, 'Change color mode', 'Dark')
    await app.type('dark')
    await app.waitFor(`${paint} === '#1e1e2e'`, 'preview the dark variant')
    expect(await app.eval(saved('mode-v1'))).toBe('light')
    await app.press('Enter')
    await app.waitFor(
      "document.querySelector('[role=option][aria-current=true]')?.innerText.includes('Dark')",
      'dark mode saved',
    )
    expect(await app.eval(saved('mode-v1'))).toBe('dark')
    await app.press('Escape')
    await app.waitFor(`document.activeElement === ${PALETTE} && ${PALETTE}.value === ''`, 'back to root')
    await app.press('Escape')
    await app.waitFor(`!${PALETTE} && ${paint} === '#1e1e2e'`, 'the dark skin after dismissal')
    expect(await app.eval("!!document.querySelector('[data-composer-input]')")).toBe(true)
  })
}, 120_000)

test('portal: palette chooses an installed pet and switches it off while staying in chat', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'palette-pets', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    const folder = join(w.home, 'pets', 'local')
    mkdirSync(folder, { recursive: true })
    const sheet = await app.eval<string>(`(()=>{
      const canvas=document.createElement('canvas')
      canvas.width=192
      canvas.height=208
      canvas.getContext('2d').fillRect(0,0,192,208)
      return canvas.toDataURL().split(',')[1]
    })()`)
    writeFileSync(join(folder, 'sprite.png'), Buffer.from(sheet, 'base64'))
    writeFileSync(join(folder, 'pet.json'), JSON.stringify({ displayName: 'Local companion' }))
    await openPalette(app)
    await drill(app, 'Pets', 'Local companion')
    await app.type('Local companion')
    await app.waitFor(`(${highlighted}).startsWith('Local companion')`, 'installed pet in the palette')
    await app.press('Enter')
    await app.waitFor("!!document.querySelector('.pet-companion .pet-sprite')", 'the pet in chat')
    await app.press('Escape')
    await app.waitFor(`document.activeElement === ${PALETTE} && ${PALETTE}.value === ''`, 'back to root')
    await drill(app, 'Pets', 'Turn off')
    await app.type('Turn off')
    await app.waitFor(`(${highlighted}).startsWith('Turn off')`, 'pet toggle')
    await app.press('Enter')
    await app.waitFor(
      "!document.querySelector('.pet-companion') && !!document.querySelector('[data-composer-input]')",
      'the pet hidden, chat still open',
    )
  })
}, 120_000)

test('portal: Marketplace imports a theme pair once and preserves a colliding local skin', async () => {
  const w = await World.create([])
  world = w
  const local = {
    name: 'vsc-sunset',
    label: 'My own sunset',
    colors: { background: '#ffffff', foreground: '#000000', primary: '#00ffff' },
  }
  const app = await w.launch({
    entry: join(import.meta.dir, 'fixture', 'marketplace.mjs'),
    prefs: {
      'hermes-desktop-mode-v1': 'light',
      'hermes-desktop-user-themes-v1': JSON.stringify({ 'vsc-sunset': local }),
    },
  })
  await guard(w, app, 'palette-marketplace', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    writeFileSync(join(w.userData, 'sample.vsix'), vsix())
    await openPalette(app)
    await drill(app, 'Change theme', 'Catppuccin')
    await drill(app, 'Install theme', 'Sunset')
    await app.type('sunset')
    await app.waitFor(`(${highlighted}).startsWith('Sunset')`, 'the Marketplace search result')
    await app.press('Enter')
    const paint = "document.documentElement.style.getPropertyValue('--theme-background-seed').toLowerCase()"
    await app.waitFor(
      `${paint}==='#ffffcc' && (${highlighted}).includes('Installed')`,
      'installed and selected',
    )
    expect(await app.eval(saved('theme-v2'))).toBe('vsc-sunset-2')
    const themes = await app.eval<Record<string, unknown>>(
      `(${saved('user-themes-v1')}).then(value=>JSON.parse(value))`,
    )
    expect(themes['vsc-sunset']).toEqual(local)
    await app.press('Enter')
    await app.press('Escape')
    await app.waitFor(`document.activeElement === ${PALETTE} && ${has('Catppuccin')}`, 'back to local themes')
    await app.type('dark')
    await app.waitFor(`(${highlighted}).startsWith('Dark')`, 'the dark palette option')
    await app.press('Enter')
    await app.waitFor(
      `${paint} === '#101820' && document.querySelector('[role=option][aria-current=true]')?.innerText.includes('Dark')`,
      'the downloaded dark colors',
    )
    expect(readFileSync(join(w.userData, 'downloads'), 'utf8')).toBe('sunset\n')
  })
}, 120_000)

const focusedSetting = (id: string) => `document.activeElement?.id === 'setting-field-appearance.${id}'`

test('portal: the palette reveals an advanced Appearance control and saved links move focus', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'appearance-link', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    await openPalette(app)
    await app.type('Hide thread timeline bars')
    await app.waitFor(`(${highlighted}).startsWith('Hide thread timeline bars')`, 'the Appearance control')
    await app.press('Enter')
    await app.waitFor(
      `${focusedSetting('hide-thread-timeline')} && !!document.activeElement.closest('details[open]')`,
      'advanced field focused',
    )
    expect(await app.eval("location.hash.includes('setting=appearance.hide-thread-timeline')")).toBe(true)
    await app.press('Tab')
    await app.waitFor(
      "document.activeElement?.getAttribute('aria-label') === 'Hide thread timeline bars'",
      'the target switch',
    )
    const search = "document.querySelector('.s-appearance [data-slot=settings-page-search] input')"
    await app.eval(`${search}.focus()`)
    await app.type('timeline')
    await app.waitFor("!!document.querySelector('.s-appearance[data-searching=true]')", 'filter applied')
    await app.eval(
      'new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))',
    )
    expect(await app.eval(`document.activeElement===${search}`)).toBe(true)
    await app.eval("location.hash='#/settings?tab=appearance&setting=appearance.tours'")
    await app.waitFor(focusedSetting('tips'), 'the shared tips and tours switch')
    await app.eval(
      "location.hash='#/settings?tab=config:appearance&page=window-layout&setting=appearance.terminal-font'",
    )
    await app.waitFor(focusedSetting('terminal-font'), 'the requested field overrides a stale page')
    await app.eval("location.hash='#/settings?tab=config:appearance&setting=appearance.unknown'")
    await app.waitFor(
      "!!document.querySelector('.s-appearance') && !document.querySelector('.s-appearance details[open]')",
      'unknown field falls back to Appearance',
    )
  })
}, 120_000)

test('portal: the palette opens desktop preferences and individual notifications without changing them', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'palette-preferences', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    for (const [name, id] of [
      ['Keep computer awake', 'advanced.keep-awake'],
      ['Quick Entry shortcut', 'advanced.quick-entry-shortcut'],
      ['Background task finished', 'notifications.kind-background-done'],
      ['Completion sound', 'notifications.completion-sound'],
    ] as const) {
      await openPalette(app)
      await app.type(name)
      await app.waitFor(`(${highlighted}).startsWith('${name}')`, name)
      await app.press('Enter')
      await app.waitFor(`document.activeElement?.id === 'setting-field-${id}'`, id)
      if (id === 'notifications.kind-background-done') {
        expect(await app.eval("!!document.activeElement.closest('details[open]')")).toBe(true)
        expect(
          await app.eval(
            "document.activeElement.querySelector('[role=switch]')?.getAttribute('aria-checked')",
          ),
        ).toBe('true')
      }
    }
  })
}, 120_000)

test('portal: every indexed control has a visible keyboard destination', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'palette-targets', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    for (const { id, view } of SETTING_FIELDS) {
      await app.eval(`location.hash='#/settings?tab=${view}&setting=${id}'`)
      await app.waitFor(
        `document.activeElement?.id === 'setting-field-${id}' && document.activeElement.offsetHeight>0`,
        id,
      )
      expect(await app.eval(`document.querySelectorAll('[id="setting-field-${id}"]').length`)).toBe(1)
    }
  })
}, 120_000)

test('portal: new chat hint follows custom bindings and starts a fresh draft', async () => {
  const w = await World.create([])
  world = w
  const key = 'hermes.desktop.keybinds'
  const app = await w.launch({ prefs: { [key]: JSON.stringify({ 'session.new': [['Mod', 'Y']] }) } })
  await guard(w, app, 'new-chat-shortcut', async () => {
    const keys =
      "[...document.querySelectorAll('.portal-new-session-main kbd')].map(e=>e.textContent.toUpperCase())"
    const input = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
    await app.waitFor(`!!${input}`, 'original composer')
    expect(await app.eval(keys)).toEqual([process.platform === 'darwin' ? '⌘' : 'CTRL', 'Y'])
    await app.eval(`${input}.focus()`)
    await app.type('Keep this draft')
    if (process.platform === 'darwin') {
      const event = { key: 'y', code: 'KeyY', windowsVirtualKeyCode: 89, modifiers: 4 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...event })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...event })
    } else await chord(app, 'Y')
    await app.waitFor(`${input}?.textContent === '' && document.activeElement === ${input}`, 'fresh composer')
    await app.click('.portal-tab')
    await app.waitFor(`${input}?.textContent === 'Keep this draft'`, 'original draft')
    await app.eval(
      `window.hermes.invoke('prefs.write',{changes:[{key:'${key}',value:JSON.stringify({'session.new':[]})}]})`,
    )
    await app.waitFor(`${keys}.length===0`, 'unbound shortcut hidden')
  })
}, 120_000)
