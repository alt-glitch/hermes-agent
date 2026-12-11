/**
 * The confirm dialog's beat as one state machine: idle (with the last failure, if any), saving
 * while one attempt of the work runs, done for the moment before the dialog closes. The rules it
 * keeps: the work runs at most once at a time, whatever arrives (a double click, Enter held down,
 * a click and an Enter); and an answer belongs to its attempt, so a late answer from an attempt a
 * reopen reset away changes nothing.
 */

export type ConfirmState =
  | { readonly kind: 'idle'; readonly error: string | null }
  | { readonly kind: 'saving'; readonly attempt: number }
  | { readonly kind: 'done' }

export type ConfirmEvent =
  /** A press of Confirm; `attempt` names the run it would start (fresh per press). */
  | { readonly kind: 'confirm'; readonly attempt: number }
  | { readonly kind: 'succeeded'; readonly attempt: number }
  | { readonly kind: 'failed'; readonly attempt: number; readonly message: string }
  /** The dialog (re)opened: a fresh beat. */
  | { readonly kind: 'reset' }

export const CONFIRM_IDLE: ConfirmState = { kind: 'idle', error: null }

const answers = (state: ConfirmState, attempt: number): boolean =>
  state.kind === 'saving' && state.attempt === attempt

/** The next state, and whether this event starts the work. */
export const confirmStep = (
  state: ConfirmState,
  event: ConfirmEvent,
): { readonly state: ConfirmState; readonly run: boolean } => {
  switch (event.kind) {
    case 'confirm':
      return state.kind === 'idle'
        ? { state: { kind: 'saving', attempt: event.attempt }, run: true }
        : { state, run: false }
    case 'succeeded':
      return { state: answers(state, event.attempt) ? { kind: 'done' } : state, run: false }
    case 'failed':
      return {
        state: answers(state, event.attempt) ? { kind: 'idle', error: event.message } : state,
        run: false,
      }
    case 'reset':
      return { state: CONFIRM_IDLE, run: false }
    default: {
      const _exhaustive: never = event
      return _exhaustive
    }
  }
}

/** While the work runs or its done beat shows, nothing dismisses the dialog or starts it again. */
export const confirmBusy = (state: ConfirmState): boolean => state.kind !== 'idle'
