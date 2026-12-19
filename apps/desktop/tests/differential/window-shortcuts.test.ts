/**
 * The window chords main claims before the page (`main/shortcuts.ts` `shortcutFor`) against
 * `main`'s own windowAcceleratorAction (electron/window-accelerator.ts: close tab, reload, zoom,
 * the swallowed auto-repeat and post-focus keyDown of #105498) and, on Linux, its find hook
 * (electron/find-in-page.ts installFindShortcut, #81727), over generated key presses on each
 * platform: the same action, or none. DevTools (Ctrl+Shift+I) and F12 have their own handlers in
 * main and their own tests here; they are not generated. Skipped unless HERMES_MAIN points at a
 * `main` checkout.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { join } from 'node:path'
import type { KeyInput, ShortcutAction } from '../../main/shortcuts.ts'
import { shortcutFor } from '../../main/shortcuts.ts'

const MAIN = process.env['HERMES_MAIN']

type Handler = (event: { preventDefault: () => void }, input: KeyInput) => void
interface MainShortcuts {
  windowAcceleratorAction: (input: KeyInput, isMac: boolean, msSinceFocus: number) => string
}
interface MainFind {
  installFindShortcut: (window: unknown, isMac: () => boolean) => () => void
}

const press = fc.record({
  type: fc.constantFrom('keyDown', 'keyDown', 'keyUp', 'char'),
  key: fc.constantFrom(
    'w',
    'W',
    'r',
    'R',
    'f',
    'F',
    '0',
    '=',
    '+',
    '-',
    '_',
    'a',
    'Enter',
    'Escape',
    'ArrowUp',
  ),
  code: fc.constant('KeyX'),
  control: fc.boolean(),
  meta: fc.boolean(),
  alt: fc.boolean(),
  shift: fc.boolean(),
  isAutoRepeat: fc.boolean(),
})
const sinceFocus = fc.oneof(
  fc.constant(Number.POSITIVE_INFINITY),
  fc.integer({ min: 0, max: 400 }),
  fc.constantFrom(199, 200, 201),
)

/** main's action for a press, as this build names it. */
const asOurs = (action: string, find: boolean): ShortcutAction | null => {
  switch (action) {
    case 'close-tab':
    case 'reload':
      return { kind: 'command', command: action }
    case 'zoom-in':
      return { kind: 'zoom', step: 1 }
    case 'zoom-out':
      return { kind: 'zoom', step: -1 }
    case 'zoom-reset':
      return { kind: 'zoom', step: 0 }
    case 'swallow':
      return { kind: 'swallow' }
    default:
      return find ? { kind: 'command', command: 'find' } : null
  }
}

test.skipIf(MAIN === undefined)('a key press in a window does what main does with it', async () => {
  const accelerator = (await import(
    join(MAIN ?? '', 'apps/desktop/electron/window-accelerator.ts')
  )) as MainShortcuts
  const findHook = (await import(join(MAIN ?? '', 'apps/desktop/electron/find-in-page.ts'))) as MainFind
  // main's find hook on a recording window (installed on Linux only, main.ts installFindShortcut).
  const handlers: Handler[] = []
  const sent: string[] = []
  findHook.installFindShortcut(
    {
      webContents: {
        isDestroyed: () => false,
        on: (_event: string, handler: Handler) => handlers.push(handler),
        off: () => undefined,
        send: (channel: string) => sent.push(channel),
      },
    },
    () => false,
  )
  const mainFinds = (input: KeyInput): boolean => {
    sent.length = 0
    for (const handler of handlers) handler({ preventDefault: () => undefined }, input)
    return sent.includes('hermes:open-find-bar')
  }
  fc.assert(
    fc.property(
      press,
      fc.constantFrom('linux', 'win32', 'darwin' as const),
      sinceFocus,
      (input, platform, ms) => {
        const theirs = asOurs(
          accelerator.windowAcceleratorAction(input, platform === 'darwin', ms),
          // main's find hook also answers the keyUp (find opens twice, the same as once): keyDowns only.
          platform === 'linux' && input.type === 'keyDown' && mainFinds(input),
        )
        expect(shortcutFor(input, platform, 'devtools', ms)).toEqual(theirs)
      },
    ),
    { numRuns: 5000 },
  )
})
