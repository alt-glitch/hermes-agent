import type { BoardNotice } from '@hermes/wire'

import type { Services } from '../app/services'
import { ALERTS_KEY, LEGACY_ALERTS, MUTED_KEY, readAlerts } from '../notify/preferences'

const endings = {
  completed: ['success', 'plugins.kanban.notify.completedTitle'],
  blocked: ['warning', 'plugins.kanban.notify.blockedTitle'],
  block_loop_detected: ['warning', 'plugins.kanban.notify.blockLoopTitle'],
  crashed: ['error', 'plugins.kanban.notify.crashedTitle'],
  gave_up: ['error', 'plugins.kanban.notify.gaveUpTitle'],
  timed_out: ['warning', 'plugins.kanban.notify.timedOutTitle'],
} as const

function isEnding(kind: string): kind is keyof typeof endings {
  return Object.hasOwn(endings, kind)
}

export function showNotice(
  { backends, bridge, kv, prefs, translator, toasts }: Services,
  profile: string,
  board: string,
  event: BoardNotice,
) {
  if (bridge.boot.window.kind !== 'main' || !isEnding(event.kind)) return
  const [kind, key] = endings[event.kind]
  const id = JSON.stringify(['kanban', backends.connection, profile, board, event.task, event.id])
  const title = translator.get().t(key)
  const message = event.title
  toasts.show({ id, kind, title, message })
  const settings = prefs.get()
  const alerts = readAlerts(settings[ALERTS_KEY], kv.get(LEGACY_ALERTS))
  if (alerts.all === false || alerts.plugin === false || (!document.hidden && document.hasFocus())) return
  void bridge
    .invoke('notify.show', { id, title, body: message.slice(0, 500), silent: settings[MUTED_KEY] === 'true' })
    .catch(() => undefined)
}
