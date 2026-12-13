/**
 * Minimize to tray: whether the user turned it on (`settings.set { minimizeToTray }`, stored in
 * `minimize-to-tray.json`) and whether a tray icon exists to hide into. Main answers both, so a
 * control shows what is true on this machine, not what was asked for: on a Linux desktop without
 * a StatusNotifier host the setting is on and the tray unavailable, and windows close as usual.
 */

import * as s from '../schema.ts'
import { invoke, out, push } from '../define.ts'

export interface TrayStatus {
  readonly enabled: boolean
  /** A tray icon is showing, so hiding a window into it leaves a way back. */
  readonly available: boolean
}

export const trayChannels = {
  'tray.status': invoke(s.none, out<TrayStatus>()),
  /** Stores the choice (as `settings.set { minimizeToTray }` does) and answers once the tray
   * settled, so the reply already says whether an icon could be shown. */
  'tray.set': invoke(s.object({ enabled: s.boolean }), out<TrayStatus>()),
  /** After every change of either half, to every window. */
  'tray.changed': push(out<TrayStatus>()),
} as const
