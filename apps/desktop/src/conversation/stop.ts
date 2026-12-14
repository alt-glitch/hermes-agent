/**
 * Stop the turn the window shows; a refused stop says so with a Retry (main `use-prompt-actions`
 * stopFailed). The stop names that turn, so one that reaches the server after the turn ended (and a
 * queued prompt started the next) is refused there instead of stopping the next turn (main's TUI
 * fences its interrupt the same way: a218e81c0d).
 */

import type { Translator } from '../i18n/load'
import { reportFailure, type Toasts } from '../notify/toasts'
import type { LiveSession } from '../session/live'

export const stopTurn = (live: LiveSession, toasts: Toasts, t: Translator): void => {
  void live.interrupt(live.transcript.get().turn?.id).then(
    undefined,
    reportFailure(toasts, t.t('desktop.stopFailed'), {
      label: t.t('desktop.stopRetry'),
      run: () => stopTurn(live, toasts, t),
    }),
  )
}
