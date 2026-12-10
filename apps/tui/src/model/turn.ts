/**
 * The turn the user is waiting on, as one explicit state: idle, sending (Enter pressed, no receipt
 * yet), running (the backend started it), stopping (an interrupt was accepted). Moves not in the
 * table are ignored, so a late or repeated event cannot put the UI in a state the backend is not.
 */

import type { TurnId } from '@hermes/wire'

export type Turn =
  | { readonly p: 'idle' }
  | { readonly p: 'sending'; readonly request: string; readonly since: number }
  | { readonly p: 'running'; readonly turn: TurnId; readonly since: number }
  | { readonly p: 'stopping'; readonly turn: TurnId; readonly since: number }

export type TurnMove =
  | { readonly m: 'send'; readonly request: string; readonly at: number }
  | { readonly m: 'refused'; readonly request: string }
  | { readonly m: 'started'; readonly turn: TurnId; readonly at: number }
  | { readonly m: 'stopping'; readonly turn: TurnId }
  | { readonly m: 'finished'; readonly turn: TurnId }
  | { readonly m: 'reset'; readonly turn: TurnId | null; readonly at: number }

const ALLOWED: Readonly<Record<Turn['p'], readonly TurnMove['m'][]>> = {
  idle: ['send', 'started', 'reset'],
  sending: ['refused', 'started', 'reset'],
  running: ['stopping', 'finished', 'reset'],
  stopping: ['finished', 'reset'],
}

export function step(turn: Turn, move: TurnMove): Turn {
  if (!ALLOWED[turn.p].includes(move.m)) return turn
  switch (move.m) {
    case 'send':
      return { p: 'sending', request: move.request, since: move.at }
    case 'refused':
      return turn.p === 'sending' && turn.request === move.request ? { p: 'idle' } : turn
    case 'started':
      return { p: 'running', turn: move.turn, since: turn.p === 'sending' ? turn.since : move.at }
    case 'stopping':
      return turn.p === 'running' && turn.turn === move.turn
        ? { p: 'stopping', turn: move.turn, since: turn.since }
        : turn
    case 'finished':
      return (turn.p === 'running' || turn.p === 'stopping') && turn.turn === move.turn ? { p: 'idle' } : turn
    case 'reset':
      return move.turn === null
        ? { p: 'idle' }
        : { p: 'running', turn: move.turn, since: 'since' in turn ? turn.since : move.at }
  }
}

export const busy = (turn: Turn): boolean => turn.p !== 'idle'
