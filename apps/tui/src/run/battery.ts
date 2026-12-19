/**
 * This machine's battery on the status line (main's `/statusbar battery`, `display.battery`; ui-tui
 * useBatteryPoll): read from the backend (`system.battery`) when the read-out is turned on and every 30 s while it
 * stays on; a failed read keeps the last good one; off forgets it.
 */

import type { Battery, WireClient } from '@hermes/wire'

/** main's BATTERY_POLL_MS: the reading is a system property, cached nowhere, cheap; 30 s keeps it fresh. */
export const BATTERY_POLL_MS = 30_000

/** Run `f` every `ms` until the returned stop is called (a test passes its own clock). */
export type Every = (f: () => void, ms: number) => () => void

const every: Every = (f, ms) => {
  const id = setInterval(f, ms)
  return () => clearInterval(id)
}

export class BatteryWatch {
  private reading: Battery | null = null
  private stop: (() => void) | null = null

  constructor(
    private readonly client: () => WireClient,
    private readonly render: () => void,
    private readonly clock: Every = every,
  ) {}

  /** The profile says the read-out is on or off (start-up, `config.changed`, `/battery`). */
  enable(on: boolean): void {
    if (on === (this.stop !== null)) return
    if (!on) {
      this.stop?.()
      this.stop = null
      this.reading = null
      return
    }
    this.stop = this.clock(() => void this.read(), BATTERY_POLL_MS)
    void this.read()
  }

  /** A reading now (`/battery status`), whether or not the read-out is on; null when the backend cannot say. */
  async read(): Promise<Battery | null> {
    const got = await this.client()
      .call('system.battery', {})
      .catch(() => null)
    if (got !== null && this.stop !== null) {
      this.reading = got
      this.render()
    }
    return got
  }

  /** What the status line shows: a reading with a percent while the read-out is on, else null. */
  shown(): Battery | null {
    return this.stop !== null && this.reading?.available === true && this.reading.percent !== null
      ? this.reading
      : null
  }
}
