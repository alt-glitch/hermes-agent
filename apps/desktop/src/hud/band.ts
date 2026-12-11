/**
 * When the HUD shows its thread band. The bar alone is the HUD at rest; the band comes up while
 * something needs reading and melts away after, like a game's chat frame (main's
 * `hud-shell.tsx`, `useRecentActivity` and `useHudHeld`):
 *
 * - typing: the composer has the keyboard; the band stays as long as it does.
 * - held: the agent is working, or waits on the user (an approval, a question): never hidden then,
 *   and for a grace hold after the turn ends, so the reply that just landed can be read.
 * - recent: for a hold after the thread changed or the user let go of the composer. A change
 *   while nobody is typing buys one hold and no more: re-arming on every streamed delta kept the
 *   band up for a whole reply on a HUD nobody was looking at (main's fix, same file).
 *
 * Pure: times are passed in, so a property test drives it with any schedule.
 */

/** How long the band lingers after activity, after letting go, and after a turn ends. */
export const HOLD_MS = 1100

export interface Band {
  /** The recent hold runs until this time (ms), or null when none was ever armed. */
  readonly recentUntil: number | null
  /** The grace hold after a turn ended runs until this time (ms). */
  readonly graceUntil: number | null
}

export const IDLE_BAND: Band = { recentUntil: null, graceUntil: null }

export type BandEvent =
  /** The thread changed (a row, a delta, a turn starting or ending). */
  | { readonly kind: 'activity'; readonly at: number; readonly typing: boolean }
  /** The user let go of the composer (it lost focus, or the window did). */
  | { readonly kind: 'let-go'; readonly at: number }
  /** The turn ended: the session stopped working. */
  | { readonly kind: 'turn-ended'; readonly at: number }

export const bandStep = (band: Band, event: BandEvent): Band => {
  switch (event.kind) {
    case 'activity': {
      const holding = band.recentUntil !== null && band.recentUntil > event.at
      return holding && !event.typing ? band : { ...band, recentUntil: event.at + HOLD_MS }
    }
    case 'let-go':
      return { ...band, recentUntil: event.at + HOLD_MS }
    case 'turn-ended':
      return { ...band, graceUntil: event.at + HOLD_MS }
    default: {
      const _exhaustive: never = event
      return _exhaustive
    }
  }
}

export interface BandFacts {
  readonly typing: boolean
  readonly busy: boolean
  /** A prompt the agent cannot continue without is open. */
  readonly awaiting: boolean
}

export const bandShown = (band: Band, facts: BandFacts, now: number): boolean =>
  facts.typing ||
  facts.busy ||
  facts.awaiting ||
  (band.recentUntil !== null && band.recentUntil > now) ||
  (band.graceUntil !== null && band.graceUntil > now)

/** The next time `bandShown` can change on its own (a hold running out), or null. */
export const bandDeadline = (band: Band, now: number): number | null => {
  const ahead = [band.recentUntil, band.graceUntil].filter((at): at is number => at !== null && at > now)
  return ahead.length === 0 ? null : Math.min(...ahead)
}
