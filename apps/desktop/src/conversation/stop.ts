/** Stop the running turn; a refused stop says so with a Retry (main `use-prompt-actions` stopFailed). */

import type { Translator } from '../i18n/load'
import { reportFailure, type Toasts } from '../notify/toasts'
import type { LiveSession } from '../session/live'

export const stopTurn = (live: LiveSession, toasts: Toasts, t: Translator): void => {
  void live.interrupt().then(
    undefined,
    reportFailure(toasts, t.t('desktop.stopFailed'), {
      label: t.t('desktop.stopRetry'),
      run: () => stopTurn(live, toasts, t),
    }),
  )
}
