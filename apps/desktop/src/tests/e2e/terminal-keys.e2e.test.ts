/** Physical X11 key events exercise Electron's real before-input-event routing. */
import { afterEach, expect, test } from 'bun:test'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { pressKeys } from '../../../tests/e2e/harness'
import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const box = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
const field =
  "document.querySelector('.workspace-console:not([hidden]) [data-terminal-status=live] textarea')"
const has = (text: string) =>
  "document.querySelector('.xterm-rows')?.textContent.includes(" + JSON.stringify(text) + ')'

test(`portal: native terminal keys edit the shell and move selected output to the existing draft`, async () => {
  const w = await World.create([])
  world = w
  const font = 'Missing; body {display: none}'
  appendFileSync(join(w.home, 'config.yaml'), '\nterminal:\n  font_family: ' + JSON.stringify(font) + '\n')
  const app = await w.launch({
    env: { HERMES_DESKTOP_SHELL: '/bin/bash', HOME: w.home, LC_ALL: 'C', HISTFILE: '/dev/null' },
  })
  await guard(w, app, 'terminal-keys-portal', async () => {
    await app.waitFor('document.hasFocus() && !!' + box, 'chat')
    await app.eval(box + '.focus()')
    await app.type('keep this')
    pressKeys('Control_L', 'grave')
    await app.waitFor(field + '===document.activeElement', 'shell')
    const family = "getComputedStyle(document.querySelector('.xterm-rows')).fontFamily"
    await app.waitFor(family + ".includes('JetBrains Mono')", 'default font fallback')
    expect(await app.eval(family)).not.toContain('Missing')
    // The PTY can echo typeahead before readline is ready. Wait for the
    // shell to evaluate a command before checking edits to its input line.
    await app.type("export MARKER=survived; PS1='shell-$MARKER> '; echo ready-$MARKER")
    await app.press('Enter')
    await app.waitFor(has('ready-survived'), 'interactive shell ready')
    await app.type('echo $MARKER wrong')
    await app.waitFor(has('$MARKER wrong'), 'ready to erase')
    pressKeys('Control_L', 'w')
    await app.waitFor('!' + has('$MARKER wrong'), 'readline word erase')
    await app.eval("window.hermes.send('clipboard.writeText',{text:'from-clipboard'})")
    pressKeys('Control_L', 'Shift_L', 'v')
    await app.waitFor(has('$MARKER from-clipboard'), 'pasted clipboard')
    await app.press('Enter')
    await app.waitFor(has('survived from-clipboard'), 'same shell')
    pressKeys('Control_L', 'r')
    await app.waitFor(has('reverse-i-search'), 'readline reverse history')
    pressKeys('Control_L', 'c')
    // Ctrl+C can flush typeahead. Wait for the prompt at the end of the
    // terminal, not an older prompt still visible above reverse search.
    await app.waitFor(
      "document.querySelector('.xterm-rows')?.textContent.trimEnd().endsWith('shell-survived>')",
      'same shell ready after interrupt',
    )
    await app.type('echo $MARKER-history')
    await app.press('Enter')
    await app.waitFor(has('survived-history'), 'same process after reverse history and Ctrl+C')
    await app.eval(
      "document.querySelector('.workspace-xterm').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true, cancelable:true, clientX:100, clientY:420,button:2}))",
    )
    const all = "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.textContent==='Select all')"
    await app.waitFor('!!' + all, 'terminal context menu')
    await app.eval(all + '.click()')
    await app.waitFor(
      field + '===document.activeElement && ' + field + ".value.includes('survived-history')",
      'mirrored selection',
      5000,
    )
    pressKeys('Control_L', 'c')
    await app.waitFor(
      "window.hermes.invoke('clipboard.readText').then(value=>value.includes('survived-history'))",
      'terminal selection copied',
    )
    pressKeys('Control_L', 'l')
    await app.waitFor(
      box + '===document.activeElement && !!' + box + ".querySelector('.composer-chip')",
      'selection in draft',
    )
    expect(await app.eval(box + '.textContent')).toContain('keep this')
    await app.click('[data-pane-active=true] [data-composer-input] .composer-chip')
    await app.waitFor(box + ".textContent.includes('survived-history')", 'inspect selected text')
    pressKeys('Control_L', 'Shift_L', 'w')
    await app.waitFor("!document.querySelector('.workspace-terminal')", 'explicit terminal close')
  })
}, 120000)
