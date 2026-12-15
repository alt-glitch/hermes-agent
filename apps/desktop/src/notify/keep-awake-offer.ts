/**
 * The one-time "Keep awake while working" offer (main's `offerKeepAwake` in store/keep-awake.ts):
 * main pushes `power.keepAwakeOffer` to the main window after the idle timer put the computer to
 * sleep mid-turn with keep-awake off. The window shows a toast that stays until dismissed, whose
 * action turns keep-awake to 'while-working', and acknowledges with `power.keepAwakeOffered`, which is
 * what stores "offered" on this computer: an offer no window showed is made again next time.
 */

import type { Bridge } from '@hermes/desktop-ipc'

import type { ReadStore } from '../core/store'
import type { Translator } from '../i18n/load'
import { reportFailure, type Toasts } from './toasts'

export const OFFER_ID = 'keep-awake-offer'

/** Answer main's offers until the returned function is called. */
export const offerKeepAwake = (
  bridge: Pick<Bridge, 'invoke' | 'on' | 'send'>,
  toasts: Toasts,
  translator: ReadStore<Translator>,
): (() => void) =>
  bridge.on('power.keepAwakeOffer', () => {
    const t = translator.get()
    toasts.show({
      id: OFFER_ID,
      kind: 'info',
      title: t.t('keepAwakeOffer.title'),
      message: t.t('keepAwakeOffer.message'),
      persistent: true,
      action: {
        label: t.t('keepAwakeOffer.action'),
        run: () =>
          void bridge
            .invoke('settings.set', { keepAwake: 'while-working' })
            .catch(reportFailure(toasts, t.t('common.error'))),
      },
    })
    bridge.send('power.keepAwakeOffered')
  })
