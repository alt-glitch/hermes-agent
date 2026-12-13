/** Open an address in the system browser; a refusal or no registered browser says so (main
 * `externalOpenFailed`), never silently does nothing. */

import type { Services } from './services'

export const openLink = (
  { bridge, toasts, t }: Pick<Services, 'bridge' | 'toasts' | 't'>,
  url: string,
): void => {
  const failed = (): void => {
    toasts.show({
      kind: 'error',
      title: t.t('externalOpenFailed.title'),
      message: t.t('externalOpenFailed.message'),
    })
  }
  void bridge.invoke('shell.openExternal', { url }).then(opened => opened || failed(), failed)
}
