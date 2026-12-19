/**
 * OS notifications: the renderer decides whether one should fire (preferences, focus, which
 * session); main shows it, shares one between peer windows, and routes a click or a button back to
 * the window that asked (`main/notify/index.ts`).
 */

import * as s from '../schema.ts'
import { id, invoke, out, push } from '../define.ts'
import type { NotificationClick } from '../types.ts'

/** The kinds Settings > Notifications switches (`main`'s `NativeNotificationKind`). */
export const NOTIFICATION_KINDS = [
  'approval',
  'input',
  'turnDone',
  'turnError',
  'backgroundDone',
  'inbox',
  'credits',
  'plugin',
] as const
export type NotificationKind = (typeof NOTIFICATION_KINDS)[number]

export interface NotificationAction {
  /** The notification's `id`, as the renderer sent it. */
  readonly id: string
  readonly sessionId: string | null
  /** The pressed button's `id`. */
  readonly actionId: string
}

export const notifyChannels = {
  /**
   * Shows one OS notification; false when this machine cannot show it. With a `kind`, windows that
   * ask for the same kind and session (or tag) within a second share one notification.
   */
  'notify.show': invoke(
    s.object({
      id,
      kind: s.optional(s.literal(...NOTIFICATION_KINDS)),
      title: s.string({ max: 500 }),
      body: s.string({ max: 5000 }),
      sessionId: s.optional(s.string({ max: 200 })),
      /** Tells apart notifications of one kind that have no session (a plugin's id). */
      tag: s.optional(s.string({ max: 200 })),
      silent: s.optional(s.boolean),
      /** Buttons, in order (macOS shows the first, Linux needs a server that draws actions). */
      actions: s.optional(s.array(s.object({ id, text: s.string({ min: 1, max: 100 }) }), { max: 4 })),
    }),
    out<boolean>(),
  ),
  /** Whether `notify.show` could show anything here; on Linux, whether a notification service is on the bus. */
  'notify.supported': invoke(s.none, out<boolean>()),
  /** The body was clicked: to the window that asked (or the main window if it is gone), now in front. */
  'notify.clicked': push(out<NotificationClick>()),
  /** A button was pressed. A session's buttons go only to the window that asked, which stays where it is. */
  'notify.action': push(out<NotificationAction>()),
  /**
   * One window owns each cue several windows would play for the same event (a reply read aloud,
   * `speak:<message id>`; a sound): true for the first to ask, false for the others (main's
   * `hermes:ambient:claim`). A `speak:` claim holds ten minutes, anything else a second.
   */
  'ambient.claim': invoke(s.object({ key: s.string({ min: 1, max: 300 }) }), out<boolean>()),
} as const
