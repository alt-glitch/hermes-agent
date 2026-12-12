/**
 * Quick entry has no backend connection of its own: its prompt goes to the main window, which
 * submits it the normal way and answers by correlation id. This is that hand-off.
 *
 * Each submit is one correlation with one lifecycle:
 *
 *   pending --ack--> answered            (the submit resolves with the answer)
 *   pending --timeout--> unconfirmed     (resolves `timeout`: unknown, never retryable)
 *   unconfirmed --ack--> answered        (the answer goes to `onLate`, once)
 *
 * An answered correlation is forgotten, so a repeated or unknown ack does nothing. A submit
 * therefore resolves exactly once, and a late answer is never lost and never delivered twice.
 */

import type { QuickEntryResult } from '@hermes/desktop-ipc'

export const SUBMIT_TIMEOUT_MS = 15_000

export const TIMEOUT_RESULT = {
  ok: false,
  code: 'timeout',
  message: 'Hermes has not confirmed the prompt yet. It may still be delivered.',
  retryable: false,
} satisfies QuickEntryResult

export interface Timers {
  /** Runs `run` after `ms`; the function it returns cancels that. */
  readonly set: (run: () => void, ms: number) => () => void
}

export interface SubmitRelayDeps {
  readonly timers: Timers
  readonly timeoutMs: number
  /** The main window answered in time and the prompt went in. */
  readonly onSuccess: () => void
  /** The main window answered after the submit had already reported `timeout`. */
  readonly onLate: (correlationId: string, result: QuickEntryResult) => void
}

type Correlation =
  | {
      readonly state: 'pending'
      readonly resolve: (result: QuickEntryResult) => void
      readonly cancel: () => void
    }
  | { readonly state: 'unconfirmed' }

export class SubmitRelay {
  readonly #deps: SubmitRelayDeps
  readonly #open = new Map<string, Correlation>()
  #sequence = 0

  constructor(deps: SubmitRelayDeps) {
    this.#deps = deps
  }

  /** Starts a submit; `forward` hands the correlation id to the main window. */
  begin(forward: (correlationId: string) => void): Promise<QuickEntryResult> {
    const correlationId = `qe-${Date.now()}-${(this.#sequence += 1)}`
    return new Promise(resolve => {
      const cancel = this.#deps.timers.set(() => {
        if (this.#open.get(correlationId)?.state !== 'pending') return
        this.#open.set(correlationId, { state: 'unconfirmed' })
        resolve({ ...TIMEOUT_RESULT, correlationId })
      }, this.#deps.timeoutMs)
      this.#open.set(correlationId, { state: 'pending', resolve, cancel })
      forward(correlationId)
    })
  }

  acknowledge(correlationId: string, result: QuickEntryResult): void {
    const correlation = this.#open.get(correlationId)
    if (correlation === undefined) return
    this.#open.delete(correlationId)
    if (correlation.state === 'unconfirmed') {
      this.#deps.onLate(correlationId, result)
      return
    }
    correlation.cancel()
    correlation.resolve(result)
    if (result.ok) this.#deps.onSuccess()
  }
}
