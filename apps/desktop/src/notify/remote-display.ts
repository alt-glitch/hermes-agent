/**
 * Software rendering on a remote display (main's RemoteDisplayBanner): when main turned the GPU off
 * because the display is not this machine's (SSH, X forwarding, Remote Desktop; or the
 * HERMES_DESKTOP_DISABLE_GPU override), the main window says so once per launch, in a toast that
 * stays until dismissed. The reason is a boot fact (`remoteDisplay`).
 */

import type { BootFacts } from '@hermes/desktop-ipc'

import type { ReadStore } from '../core/store'
import type { Translator } from '../i18n/load'
import type { Toasts } from './toasts'

export const REMOTE_DISPLAY_ID = 'remote-display'

export const announceRemoteDisplay = (
  boot: Pick<BootFacts, 'remoteDisplay'>,
  toasts: Toasts,
  translator: ReadStore<Translator>,
): void => {
  const reason = boot.remoteDisplay ?? null
  if (reason === null || reason === '') return
  toasts.show({
    id: REMOTE_DISPLAY_ID,
    kind: 'info',
    message: translator.get().t('remoteDisplayBanner.message', { reason }),
    persistent: true,
  })
}
