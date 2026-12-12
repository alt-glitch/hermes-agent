import { afterEach, expect, test } from 'bun:test'
import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const key = async (app: AppWindow, letter: string, shift = false) => {
  const base = {
    key: letter.toLowerCase(),
    code: 'Key' + letter,
    windowsVirtualKeyCode: letter.charCodeAt(0),
    modifiers: shift ? 10 : 2,
  }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const run = async (app: AppWindow, label: string, toggle = false) => {
  await key(app, 'K')
  const palette = "document.querySelector('[role=dialog] [role=combobox]')"
  await app.waitFor('document.activeElement===' + palette, 'command palette')
  await app.type(label)
  const row =
    "[...document.querySelectorAll('[role=option]')].find(row=>row.textContent.startsWith(" +
    JSON.stringify(label) +
    '))'
  await app.waitFor('!!(' + row + ')', label)
  await app.eval('(' + row + ').click()')
  if (toggle) await app.press('Escape')
  await app.waitFor('!' + palette, 'palette closed')
}

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: interface mode leaves advanced panes and unsent drafts intact`, async () => {
    const w = await World.create([])
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'mode-' + shell, async () => {
      const composer = "document.querySelector('[data-composer-input]')"
      const status = "!!document.querySelector('.classic-status-bar, .portal-status-bar[data-expanded=true]')"
      const panel = "!!document.querySelector('.workspace-panel')"
      await app.waitFor('!!' + composer, 'chat ready')
      await app.eval(composer + '.focus()')
      await app.type('A draft before switching')
      await key(app, 'J')
      await app.waitFor(panel + ' && ' + status, 'advanced layout')
      await run(app, 'Switch to Simple mode')
      await app.waitFor('!' + panel + ' && !' + status, 'simple layout')
      if (shell === 'classic')
        expect(await app.eval("!!document.querySelector('.classic-profile-rail')")).toBe(false)
      await run(app, 'Toggle logs', true)
      await app.waitFor("!!document.querySelector('.workspace-logs .cc-log')", 'temporary logs panel')
      await run(app, 'Switch to Advanced mode')
      await app.waitFor(
        panel + ' && ' + status + " && !document.querySelector('.workspace-logs')",
        'restored advanced layout',
      )
      expect(await app.eval(composer + '.textContent')).toBe('A draft before switching')
      if (shell === 'classic') {
        await run(app, 'Toggle profile rail', true)
        await app.waitFor(
          "!document.querySelector('.classic-profile-rail') && !!document.querySelector('.classic-status-profile')",
          'profile picker in the footer',
        )
        await run(app, 'Toggle profile rail', true)
        await app.waitFor("!!document.querySelector('.classic-profile-rail')", 'restored rail')
      }
      await key(app, 'F', true)
      await app.waitFor(
        "document.activeElement?.matches('.classic-search input,.portal-chat-search input')",
        'sidebar search',
      )
    })
  }, 120000)
}
