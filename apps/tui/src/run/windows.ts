/** Context windows by conversation and model (`session.info`), asked for once each. */

import type { SessionId } from '@hermes/wire'

export class ContextWindows {
  private readonly known = new Map<string, number | null>()

  constructor(
    /** The window `session.info` reports, or null when it could not be asked. */
    private readonly ask: (session: SessionId) => Promise<number | null>,
    /** A window arrived for *session*: redraw if it is still the one on screen. */
    private readonly arrived: (session: SessionId) => void,
  ) {}

  /** The window for *session* on *model*, null until it is known; the first call asks. */
  of(session: SessionId, model: string): number | null {
    const key = `${session}\u0000${model}`
    if (this.known.has(key)) return this.known.get(key) ?? null
    this.known.set(key, null)
    void (async () => {
      // A failed ask leaves the gauge as a bare count; it is not retried on every frame.
      const window = await this.ask(session)
      if (window === null) return
      this.known.set(key, window)
      this.arrived(session)
    })()
    return null
  }
}
