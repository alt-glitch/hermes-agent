/**
 * The remote-display notice (notify/remote-display.ts), main's RemoteDisplayBanner: with a reason in
 * the boot facts the main window shows one toast that stays until dismissed, with main's words and
 * the reason; with none (or a stand-in bridge without the fact) nothing is shown.
 */

import { expect, test } from 'bun:test'

import { createStore } from '../../core/store'
import { loadTranslator } from '../../i18n/load'
import { announceRemoteDisplay, REMOTE_DISPLAY_ID } from '../../notify/remote-display'
import { createToasts } from '../../notify/toasts'

const t = await loadTranslator('en')
/** Toasts whose timers are recorded: a toast that stays never arms one. */
const toasts = (armed: number[] = []) =>
  createToasts({
    after: ms => {
      armed.push(ms)
      return () => {}
    },
  })

test('a remote display is announced once, in a toast that stays', () => {
  const armed: number[] = []
  const shown = toasts(armed)
  announceRemoteDisplay({ remoteDisplay: 'ssh-session' }, shown, createStore(t))
  expect(armed).toEqual([])
  expect(shown.state.get()).toMatchObject([
    {
      id: REMOTE_DISPLAY_ID,
      kind: 'info',
      message:
        'Software rendering active — remote display detected (ssh-session). GPU acceleration is disabled to prevent flickering.',
    },
  ])
})

test('a local display, or a bridge without the fact, shows nothing', () => {
  for (const boot of [{ remoteDisplay: null }, {}]) {
    const shown = toasts()
    announceRemoteDisplay(boot, shown, createStore(t))
    expect(shown.state.get()).toEqual([])
  }
})
