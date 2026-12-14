/**
 * The keep-awake offer (main's keep-awake-controller.ts): after the idle timer put the computer to
 * sleep mid-turn with keep-awake off, the next wake offers "While working", once per computer.
 */

import type { KeepAwake } from '@hermes/desktop-ipc'

/** A sleep after at least this long without input was the idle timer's, not the user closing the lid. */
export const IDLE_SLEEP_MIN_SECONDS = 55

export interface SleepOfferDeps {
  /**
   * Whether the offer was made on this computer already (`keep-awake.json` `offered`, set when the
   * main window says it showed it: `power.keepAwakeOffered`).
   */
  readonly offered: () => boolean
  /** Asks the main window to show the offer; false when there is none to show it in. */
  readonly offer: () => boolean
}

/**
 * The one-time offer (main's keep-awake-controller.ts): when the idle timer put the computer to
 * sleep in the middle of a turn while keep-awake was off, the next wake offers "While working",
 * once per computer.
 */
export class SleepOffer {
  readonly #deps: SleepOfferDeps
  #sleptMidTurn = false

  constructor(deps: SleepOfferDeps) {
    this.#deps = deps
  }

  suspended(mode: KeepAwake, working: boolean, idleSeconds: number): void {
    this.#sleptMidTurn = mode === 'off' && working && idleSeconds >= IDLE_SLEEP_MIN_SECONDS
  }

  /** On wake: true when the main window was asked to show the offer. */
  resumed(): boolean {
    const asked = this.#sleptMidTurn && !this.#deps.offered() && this.#deps.offer()
    this.#sleptMidTurn = false
    return asked
  }
}
