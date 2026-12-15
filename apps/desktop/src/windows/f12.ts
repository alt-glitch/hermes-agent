/**
 * F12 for this window's keybindings (main's use-keybinds.ts F12 ownership, 352b89d466). F12 toggles
 * DevTools in main and Chromium takes it before the page sees it, so a binding on F12 could never
 * run. While a binding uses F12, or a binding is being recorded, the window claims the key
 * (`window.claimF12`); main then stops each press and forwards it (`window.f12`), and it is dispatched
 * here as a keydown where focus is, so the keyboard handler and the recorder see an ordinary press.
 */

import type { Bridge } from '@hermes/desktop-ipc'

import type { ReadStore } from '../core/store'
import { bindingsFrom, chordsOf, KEY_ACTIONS, KEYBINDS_PREF } from '../settings/keymap'

export interface F12 {
  /** A binding is being recorded until the returned function is called: F12 is the page's meanwhile. */
  record(): () => void
}

/** Whether the user's bindings put an action on F12 (alone or with modifiers). */
export const boundToF12 = (raw: string | undefined): boolean => {
  const user = bindingsFrom(raw)
  return KEY_ACTIONS.some(action => chordsOf(action.id, user).some(chord => chord.at(-1) === 'F12'))
}

export const createF12 = (
  bridge: Pick<Bridge, 'send' | 'on'>,
  prefs: ReadStore<Readonly<Record<string, string>>>,
  focused: () => EventTarget,
): F12 => {
  let recording = 0
  let claimed = false
  const update = () => {
    const next = recording > 0 || boundToF12(prefs.get()[KEYBINDS_PREF])
    if (next === claimed) return
    claimed = next
    bridge.send('window.claimF12', { claimed })
  }
  prefs.subscribe(update)
  update()
  bridge.on('window.f12', key =>
    focused().dispatchEvent(
      new KeyboardEvent('keydown', {
        key: key.key,
        code: key.code,
        altKey: key.alt,
        ctrlKey: key.control,
        metaKey: key.meta,
        shiftKey: key.shift,
        repeat: key.repeat,
        bubbles: true,
        cancelable: true,
      }),
    ),
  )
  return {
    record: () => {
      recording += 1
      update()
      let done = false
      return () => {
        if (done) return
        done = true
        recording -= 1
        update()
      }
    },
  }
}
