/** Real local sessions. Closing a tab must dispose its own PTY only. */
import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { pressKeys } from '../../../tests/e2e/harness'
import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const current = 'document.querySelector(\'.workspace-terminal [role=tab][aria-selected="true"]\')'
const ready =
  'document.querySelector(\'.workspace-console:not([hidden]) [data-terminal-status="live"] textarea\')===document.activeElement'
const output = "document.querySelector('.workspace-console:not([hidden]) .xterm-rows')?.textContent"
const tabCount = "document.querySelectorAll('.workspace-terminal [role=tab]').length"

const resizeTerminal = async (app: AppWindow) => {
  const divider = "document.querySelector('.workspace-terminal [role=separator]')"
  const rect = await app.eval<{ top: number; width: number }>(divider + '.getBoundingClientRect().toJSON()')
  const drag = (type: string, offset: number) =>
    app.page.call('Input.dispatchMouseEvent', {
      type,
      button: 'left',
      buttons: type === 'mouseReleased' ? 0 : 1,
      clickCount: 1,
      x: rect.width / 2,
      y: rect.top + 3 - offset,
    })
  await drag('mousePressed', 0)
  await drag('mouseMoved', 86)
  await drag('mouseReleased', 86)
  await app.waitFor(divider + '.getBoundingClientRect().top < ' + (rect.top - 68), 'larger live shell')
  const before = await app.eval<number>(divider + '.getBoundingClientRect().top')
  await app.eval(divider + '.focus()')
  pressKeys('Down')
  await app.waitFor(divider + '.getBoundingClientRect().top > ' + before, 'keyboard resize')
  await app.eval(divider + ".dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))")
  await app.waitFor(divider + '.getBoundingClientRect().top === ' + rect.top, 'default terminal size')
}

const contextAction = async (app: AppWindow, name: string) => {
  await app.eval(
    current +
      ".dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2,clientX:140,clientY:450}))",
  )
  const action =
    "[...document.querySelectorAll('[role=menuitem]')].find(item=>item.textContent===" +
    JSON.stringify(name) +
    ')'
  await app.waitFor('!!' + action, 'terminal tab menu ' + name)
  await app.eval(action + '.click()')
  await app.waitFor("!document.querySelector('[role=menu]')", 'terminal menu closed')
}

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': workspace terminal remembers its directory, name and scrollback after a shell exits',
    async () => {
      const w = await World.create([])
      world = w
      const folder = join(w.dir, 'Terminal cwd')
      mkdirSync(folder)
      writeFileSync(join(folder, 'marker.txt'), 'working directory restored\n')
      const app = await w.launch({
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
      })
      await guard(w, app, 'terminal-reconnect-' + shell, async () => {
        await app.waitFor(
          "document.hasFocus() && !!document.querySelector('[data-composer-input]')",
          'chat ready',
        )
        pressKeys('Control_L', 'grave')
        await app.waitFor(ready, 'focused shell')
        await app.type('cd ' + JSON.stringify(folder) + ' && export KEEP=running; echo first-$KEEP')
        await app.press('Enter')
        await app.waitFor(output + ".includes('first-running')", 'running shell')
        await app.waitFor(current + '?.title===' + JSON.stringify(folder), 'change of shell directory')
        await resizeTerminal(app)
        await contextAction(app, 'Rename…')
        await app.waitFor("document.activeElement.matches('.app-dialog input')", 'editing title')
        await app.type('Build logs')
        await app.press('Enter')
        await app.waitFor(current + "?.textContent.trim()==='Build logs'", 'named terminal')
        await app.click('.workspace-terminal [role=tab]')
        await app.waitFor(ready, 'focus after rename')
        await app.type('echo renamed-$KEEP')
        await app.press('Enter')
        await app.waitFor(output + ".includes('renamed-running')", 'same process after rename')
        await app.type('exit')
        await app.press('Enter')
        await app.waitFor("!!document.querySelector('[data-terminal-status=stopped]')", 'shell exited')
        await app.press('Enter')
        await app.waitFor(ready, 'new shell after Enter')
        await app.type('cat marker.txt')
        await app.press('Enter')
        await app.waitFor(
          output + ".includes('working directory restored') && " + output + ".includes('renamed-running')",
          'new shell in same directory and old scrollback',
        )
        await app.click('button[aria-label="New terminal"]')
        await app.waitFor(tabCount + '===2 && ' + ready, 'another tab')
        await app.click('.workspace-terminal [role=tab]')
        await app.waitFor(current + "?.textContent.trim()==='Build logs' && " + ready, 'first tab selected')
        await contextAction(app, 'Close others')
        await app.waitFor(
          tabCount + '===1 && ' + current + "?.textContent.trim()==='Build logs'",
          'only named tab',
        )
        await contextAction(app, 'Close all')
        await app.waitFor("!document.querySelector('.workspace-terminal')", 'all terminals closed')
      })
    },
    120000,
  )
}

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': workspace terminal restores saved tabs after restart without launching dormant shells',
    async () => {
      const w = await World.create([])
      world = w
      const folder = join(w.dir, 'Saved folder')
      mkdirSync(folder)
      writeFileSync(join(folder, 'marker.txt'), 'found saved directory\n')
      const launcher = join(w.dir, 'tracked-shell')
      const count = () => readFileSync(join(w.dir, 'started'), 'utf8').trim().split('\n').length
      writeFileSync(
        launcher,
        `#!/bin/sh
echo started >> "$(dirname "$0")/started"
exec /bin/bash --noprofile --norc -i
`,
        { mode: 0o700 },
      )
      const env = { HERMES_DESKTOP_SHELL: launcher, HOME: w.dir }
      const app = await w.launch({
        env,
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
      })
      await guard(w, app, 'save-terminals-' + shell, async () => {
        await app.waitFor("document.hasFocus() && !!document.querySelector('[data-composer-input]')", 'chat')
        pressKeys('Control_L', 'grave')
        await app.waitFor(ready, 'shell')
        await app.click('button[aria-label="New terminal"]')
        await app.waitFor(tabCount + '===2 && ' + ready, 'second shell')
        await app.type('cd ' + JSON.stringify(folder) + ' && export ONE_TIME=private')
        await app.press('Enter')
        await app.waitFor(current + '?.title===' + JSON.stringify(folder), 'saved directory')
        await contextAction(app, 'Rename…')
        await app.waitFor("document.activeElement.matches('.app-dialog input')", 'editing title')
        await app.type('My console')
        await app.press('Enter')
        await app.waitFor(current + "?.textContent.trim()==='My console'", 'title saved')
        expect(count()).toBe(2)
        if (!app.process) throw new Error('Missing Electron process')
        const exited = once(app.process, 'exit')
        await app.eval("window.hermes.send('app.quit')")
        expect((await exited)[0]).toBe(0)
      })
      const again = await w.launch({ env })
      await guard(w, again, 'restore-terminals-' + shell, async () => {
        await again.waitFor(
          "document.hasFocus() && !!document.querySelector('[data-composer-input]') && " + tabCount + '===2',
          'saved tabs',
        )
        expect(await again.eval("!!document.querySelector('.workspace-xterm')")).toBe(false)
        expect(count()).toBe(2)
        pressKeys('Control_L', 'grave')
        await again.waitFor(
          ready + ' && ' + current + "?.textContent.trim()==='My console'",
          'saved selection',
        )
        await again.type('echo fresh-$ONE_TIME; cat marker.txt')
        await again.press('Enter')
        await again.waitFor(output + ".includes('found saved directory')", 'fresh shell in saved folder')
        expect(await again.eval<string>(output)).not.toContain('fresh-private')
        expect(count()).toBe(3)
        await again.click('.workspace-terminal [role=tab]')
        await again.waitFor(ready + ' && ' + current + "?.textContent.trim()!=='My console'", 'other tab')
        await again.type('echo other-$((1+1))')
        await again.press('Enter')
        await again.waitFor(output + ".includes('other-2')", 'other shell')
        expect(count()).toBe(4)
        await contextAction(again, 'Close all')
        await again.waitFor("!document.querySelector('.workspace-terminal')", 'all terminals closed')
      })
    },
    120000,
  )
}
