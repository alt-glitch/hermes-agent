/**
 * Who plays a cue every window would play for the same backend event (`ambient.claim`, main's
 * event-dedupe.ts `createAmbientClaimArbiter`). Each window is its own renderer and reacts to the
 * same event on its own; main handles IPC one message at a time, so it is the race-free owner: the
 * first window to claim a key wins and the others stay quiet. A cue's claim holds a second; a reply
 * read aloud (`speak:<message id>`) holds ten minutes, since a peer can claim it long after (a chat
 * window hidden under the HUD is throttled and hears the reply late: it was read twice, main #99717).
 * Stale keys are dropped on every claim, so the map stays small.
 */

export const CUE_MS = 1000
export const SPEECH_MS = 10 * 60_000

export class AmbientClaims {
  readonly #claimed = new Map<string, number>()
  readonly #now: () => number

  constructor(now: () => number = Date.now) {
    this.#now = now
  }

  /** True when this caller owns `key` (nobody claimed it within its hold). */
  claim(key: string): boolean {
    const now = this.#now()
    for (const [claimed, at] of this.#claimed)
      if (now - at >= (claimed.startsWith('speak:') ? SPEECH_MS : CUE_MS)) this.#claimed.delete(claimed)
    if (this.#claimed.has(key)) return false
    this.#claimed.set(key, now)
    return true
  }
}
