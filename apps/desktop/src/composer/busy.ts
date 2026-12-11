/**
 * What a send does while the agent works (main `busy-submit-state.ts`, `busy-input-mode.ts`).
 * Enter follows the agent's `display.busy_input_mode`: `interrupt` (redirect the live turn, the
 * default), `steer` (after its next tool call) or `queue` (the next turn). Files, and a turn parked
 * on a question card, always queue: a redirect or a steer cannot carry files, and a parked turn
 * cannot take a steer. The Steer and Queue buttons offer the other two.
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

/** How Enter sends: null when the agent is idle (a plain send). */
export const enterMode = (s: BusyState): BusyMode | null =>
  !s.busy ? null : s.files > 0 || s.card ? 'queue' : s.mode

/** Steer is offered mid-turn for words alone, when Enter does not already steer. */
export const canSteer = (s: BusyState): boolean =>
  s.busy &&
  s.files === 0 &&
  !s.card &&
  s.text.trim() !== '' &&
  !s.text.trim().startsWith('/') &&
  s.mode !== 'steer'

/** Queue is offered mid-turn for anything to send, when Enter does not already queue. */
export const canQueue = (s: BusyState): boolean =>
  s.busy && (s.text.trim() !== '' || s.files > 0) && !s.card && enterMode(s) !== 'queue'
