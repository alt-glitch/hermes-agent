/**
 * What the machine says about the user and its power: on battery or not, the user present, idle
 * or away (locked), and a wake from sleep or a screen unlock (when an idle socket may have
 * dropped). Main samples it, since a hidden window's timers are throttled.
 */

import * as s from '../schema.ts'
import { invoke, out, push, send } from '../define.ts'

export interface PowerState {
  readonly onBattery: boolean
  /** Seconds since the last input anywhere; null where the OS clock is not trustworthy (Linux). */
  readonly idleSeconds: number | null
  /** The screen is locked (reported on macOS and Windows only). */
  readonly locked: boolean
  /** Grows with every sample, so a late delivery can be dropped. */
  readonly seq: number
}

export const powerChannels = {
  'power.state': invoke(s.none, out<PowerState>()),
  'power.changed': push(out<PowerState>()),
  /** The machine woke from sleep or the screen was unlocked: re-check connections. */
  'power.resumed': push(out<{ readonly at: number }>()),
  /**
   * To the main window, once per computer: the idle timer put it to sleep mid-turn with keep-awake
   * off; the window offers "Keep awake while working".
   */
  'power.keepAwakeOffer': push(out<null>()),
  /** From the main window: it showed the offer, so it is never made again on this computer. */
  'power.keepAwakeOffered': send(s.none),
} as const
