/**
 * This machine's battery on the status line (main's `/statusbar battery`, `display.battery`; ui-tui
 * useBatteryPoll): read from the backend (`system.battery`) when the read-out is turned on and every 30 s while it
 * stays on (the app's clock ticks it); a failed read keeps the last good one; off forgets it.
 */

import type { Battery, WireClient } from '@hermes/wire'

/** main's BATTERY_POLL_MS: the reading is a system property and cheap; 30 s keeps it fresh without churn. */
export const BATTERY_POLL_MS = 30_000

export class BatteryWatch {
  private on = false
  private reading: Battery | null = null
  private asked = Number.NEGATIVE_INFINITY

  constructor(
    private readonly client: () => WireClient,
    private readonly render: () => void,
  ) {}

  /** The profile says the read-out is on or off (start-up, `config.changed`, `/statusbar battery`). */
  enable(on: boolean, now = Date.now()): Promise<void> {
    if (on === this.on) return Promise.resolve()
    this.on = on
    this.reading = null
    this.asked = Number.NEGATIVE_INFINITY
    return this.tick(now)
  }

  /** The app's clock: a reading when the read-out is on and the last was asked for 30 s ago or more. */
  async tick(now = Date.now()): Promise<void> {
    if (!this.on || now - this.asked < BATTERY_POLL_MS) return
    this.asked = now
    const got = await this.read()
    if (got !== null && this.on) {
      this.reading = got
      this.render()
    }
  }

  /** A reading now (`/statusbar battery status`), on or off; null when the backend cannot say. */
  read(): Promise<Battery | null> {
    return this.client()
      .call('system.battery', {})
      .catch(() => null)
  }

  /** What the status line shows: a reading with a percent while the read-out is on, else null. */
  shown(): Battery | null {
    return this.on && this.reading?.available === true && this.reading.percent !== null ? this.reading : null
  }
}
