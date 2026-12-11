/**
 * What a send does while the agent works (main `busy-submit-state.ts`, `controls.tsx`).
 * Words alone steer the way the agent's `display.busy_input_mode` says: `interrupt` (redirect the
 * live turn, the default), `steer` (after its next tool call) or `queue` (the next turn). Files, a
 * slash command, and a turn parked on a question card cannot be steered: anything to send queues,
 * and an empty composer's Enter stops the turn.
 */

import type { BusyMode, ConfigSnapshot, Json } from '@hermes/wire'

const isRecord = (value: Json | undefined): value is { readonly [key: string]: Json } =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const field = (value: Json | undefined, key: string): Json | undefined =>
  isRecord(value) ? value[key] : undefined

/** `display.busy_input_mode`, read as main reads it: anything unknown is `interrupt`. */
export const busyInputMode = (config: ConfigSnapshot | null): BusyMode => {
  const raw = field(config?.values['display'], 'busy_input_mode')
  const mode = typeof raw === 'string' ? raw.trim().toLowerCase() : ''
  return mode === 'steer' || mode === 'queue' ? mode : 'interrupt'
}

export interface BusyState {
  readonly busy: boolean
  readonly text: string
  readonly files: number
  /** A question card is open on this chat. */
  readonly card: boolean
  readonly mode: BusyMode
}

/** What Enter (and the classic primary button) does mid-turn. */
export type BusyAction = BusyMode | 'stop'

export const hasPayload = (s: BusyState): boolean => s.text.trim() !== '' || s.files > 0

/** Mid-turn, words alone, not a slash command, no card waiting. */
export const canSteer = (s: BusyState): boolean => {
  const words = s.text.trim()
  return s.busy && !s.card && s.files === 0 && words !== '' && !words.startsWith('/')
}

/** How Enter sends: null while the agent is idle (a plain send). */
export const busyAction = (s: BusyState): BusyAction | null =>
  !s.busy ? null : canSteer(s) ? s.mode : hasPayload(s) ? 'queue' : 'stop'
