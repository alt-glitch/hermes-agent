/**
 * The terminal pane in the real app, in both shells: open it (Ctrl+` in the portal, the status
 * bar's terminal item in the classic shell), type into a real shell and see its answer, narrow the
 * pane and see the shell told the new size, hide the pane and bring it back from the titlebar and
 * still see the scrollback, with the same shell.
 *
 * The screen is a canvas, so the test reads it the way a user copies it: Select all from the
 * screen's right-click menu, which puts the text where the Edit menu's Copy takes it from.
 */

import { afterEach, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { until, World, type AppWindow } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const SCREEN = `document.querySelector('[data-slot="terminal-instance"]:not(.invisible)')`
const TABS = `[...document.querySelectorAll('[aria-label="Terminals"] [role="tab"]')]`

/** Everything on the visible screen and in its scrollback, through Select all. */
const screenText = async (window: AppWindow): Promise<string> => {
  await window.eval(`(() => {
    const screen = ${SCREEN}
    const box = screen.getBoundingClientRect()
    screen.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, clientX: box.x + 20, clientY: box.y + 20, button: 2 }))
  })()`)
  const item = `[...document.querySelectorAll('[role="menuitem"]')].find(e => e.innerText.trim() === 'Select all')`
  await window.waitFor(`!!(${item})`, 'Select all in the screen menu')
  await window.eval(`(${item}).click()`)
  await window.waitFor(`!document.querySelector('[role="menu"]')`, 'the menu to close')
  return window.eval<string>(`${SCREEN}.querySelector('.xterm-helper-textarea').value`)
}

const screenShows = (window: AppWindow, what: RegExp, label: string): Promise<string> =>
  until(
    async () => {
      const text = await screenText(window)
      return what.test(text) ? text : null
    },
    20_000,
    label,
  )

/** Types a line into the focused shell. */
const run = async (window: AppWindow, line: string): Promise<void> => {
  await window.eval(`${SCREEN}.querySelector('.xterm-helper-textarea').focus()`)
  await window.type(line)
  await window.press('Enter')
}

/** `stty size` answers `rows cols`; the last answer on the screen. */
const lastSize = (text: string): number => {
  const answers = [...text.matchAll(/^(\d+) (\d+)\s*$/gm)]
  const last = answers.at(-1)
  if (last === undefined) throw new Error(`no stty answer in ${JSON.stringify(text.slice(-400))}`)
  return Number(last[2])
}

for (const shell of SHELLS) {
  test(`${shell}: a shell in the terminal pane answers, follows the pane's size, and keeps its scrollback`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `terminal-${shell}`, async () => {
      if (shell === 'portal') {
        await window.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the app')
        // Ctrl+` (main's binding for Toggle terminal).
        const key = { key: '`', code: 'Backquote', windowsVirtualKeyCode: 192, modifiers: 2 }
        await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
        await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      } else {
        await window.waitFor(`!!document.querySelector('[title="Show terminal"]')`, 'the status bar item')
        await window.click('[title="Show terminal"]')
      }
      await window.waitFor(
        `${TABS}.length === 1 && ${TABS}[0].innerText.trim() !== 'Terminal'`,
        'a started shell',
      )
      await window.waitFor(
        `document.activeElement?.classList.contains('xterm-helper-textarea')`,
        'the keyboard in the terminal',
      )

      await run(window, 'echo hermes-$((6*7))')
      await screenShows(window, /^hermes-42\s*$/m, 'hermes-42 on the screen')

      await run(window, 'stty size')
      const wide = lastSize(await screenShows(window, /^\d+ \d+\s*$/m, 'the first stty answer'))
      await window.eval(`document.querySelector('[data-slot="right-sidebar"]').style.width = '240px'`)
      await until(
        async () => {
          await run(window, 'stty size')
          const narrow = lastSize(await screenText(window))
          return narrow < wide ? narrow : null
        },
        20_000,
        `fewer columns than ${wide} after narrowing the pane`,
      )

      const shellName = await window.eval<string>(`${TABS}[0].innerText.trim()`)
      await window.click('[aria-label="Hide terminal"]')
      await window.waitFor(`!document.querySelector('[data-slot="right-sidebar"]')`, 'the pane hidden')
      await window.click('[aria-label="Show right sidebar"]')
      await window.waitFor(`!!document.querySelector('[data-slot="right-sidebar"]')`, 'the pane back')
      await window.waitFor(
        `${TABS}.length === 1 && ${TABS}[0].innerText.trim() === ${JSON.stringify(shellName)}`,
        'the same one tab',
      )
      await screenShows(window, /^hermes-42\s*$/m, 'hermes-42 still on the screen')
    })
  }, 120_000)
}
