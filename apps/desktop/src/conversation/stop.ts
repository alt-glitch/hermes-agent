/**
 * Stop the turn the window shows; a refused stop says so with a Retry (main `use-prompt-actions`
 * stopFailed). The stop names that turn, so one that reaches the server after the turn ended (and a
 * queued prompt started the next) is refused there instead of stopping the next turn (main's TUI
 * fences its interrupt the same way: a218e81c0d). It is a person's Stop, so what is queued is held
 * until they resume it or send something new (main's desktop: "Stop pauses the queue", 26f5606838).
 */

import type { Translator } from '../i18n/load'
import { reportFailure, type Toasts } from '../notify/toasts'
import type { LiveSession } from '../session/live'
import { stopTarget } from '../transcript/view'

export const stopTurn = (live: LiveSession, toasts: Toasts, t: Translator): void => {
  void live.interrupt(stopTarget(live.transcript.get()), true).then(
    undefined,
    reportFailure(toasts, t.t('desktop.stopFailed'), {
      label: t.t('desktop.stopRetry'),
      run: () => stopTurn(live, toasts, t),
    }),
  )
}
