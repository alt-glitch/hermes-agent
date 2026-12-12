/** Real local sessions. Closing a tab must dispose its own PTY only. */
import { afterEach, test } from 'bun:test'
import { mkdirSync, writeFileSync } from 'node:fs'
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
