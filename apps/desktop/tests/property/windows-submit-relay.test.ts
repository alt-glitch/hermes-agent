/**
 * Bug class T10 (a send is delivered at most once and never silently lost), as quick entry has
 * it (main's #85590): the quick-entry window hands its prompt to the main window and waits for
 * the answer by correlation id. A submit that times out has an unknown outcome; its late answer
 * must reach the quick-entry window once, and a repeated, stray or late answer must never
 * resolve a submit twice or report success for one already reported as timed out.
 *
 * Here: generated interleavings of submits, answers (to a live, finished or unknown id, ok or
 * not, repeated) and timeouts, against a model of what each submit should report.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { QuickEntryResult } from '@hermes/desktop-ipc'
import { SubmitRelay, TIMEOUT_RESULT } from '../../main/windows/submit-relay.ts'

type Op =
  | { readonly op: 'submit' }
  | { readonly op: 'ack'; readonly pick: number; readonly ok: boolean }
  | { readonly op: 'stray'; readonly ok: boolean }
  | { readonly op: 'timeout'; readonly pick: number }

const ops = fc.array(
  fc.oneof(
    fc.constant({ op: 'submit' as const }),
    fc.record({ op: fc.constant('ack' as const), pick: fc.nat(10), ok: fc.boolean() }),
    fc.record({ op: fc.constant('stray' as const), ok: fc.boolean() }),
    fc.record({ op: fc.constant('timeout' as const), pick: fc.nat(10) }),
  ),
  { maxLength: 50 },
)

const answer = (ok: boolean): QuickEntryResult =>
  ok ? { ok: true } : { ok: false, code: 'failed', message: 'no', retryable: true }

// The reproduced shape: a submit times out, then its answer arrives twice.
const LATE_TWICE: Op[] = [
  { op: 'submit' },
  { op: 'timeout', pick: 0 },
  { op: 'ack', pick: 0, ok: true },
  { op: 'ack', pick: 0, ok: true },
]

describe('quick-entry submit relay', () => {
  test('each submit resolves once; a late answer arrives once; stray answers do nothing', async () => {
    await fc.assert(
      fc.asyncProperty(ops, async run => {
        const timers = new Map<number, () => void>()
        let nextTimer = 0
        const late: { id: string; result: QuickEntryResult }[] = []
        let successes = 0
        const relay = new SubmitRelay({
          timers: {
            set: fire => {
              const id = nextTimer++
              timers.set(id, fire)
              return () => void timers.delete(id)
            },
          },
          timeoutMs: 15_000,
          onSuccess: () => void (successes += 1),
          onLate: (id, result) => void late.push({ id, result }),
        })
        const submits: { id: string; timer: number; outcomes: QuickEntryResult[] }[] = []
        const expected: {
          result: QuickEntryResult | null
          late: QuickEntryResult | null
          answered: boolean
        }[] = []
        let expectedSuccesses = 0
        for (const step of run) {
          if (step.op === 'submit') {
            const timer = nextTimer
            let id = ''
            const entry = { id, timer, outcomes: [] as QuickEntryResult[] }
            void relay.begin(correlationId => (id = correlationId)).then(r => void entry.outcomes.push(r))
            entry.id = id
            submits.push(entry)
            expected.push({ result: null, late: null, answered: false })
          } else if (step.op === 'stray') {
            relay.acknowledge('qe-nobody', answer(step.ok))
          } else {
            const index = step.pick % Math.max(1, submits.length)
            const submit = submits[index]
            const model = expected[index]
            if (submit === undefined || model === undefined) continue
            if (step.op === 'timeout') {
              timers.get(submit.timer)?.()
              if (model.result === null) model.result = { ...TIMEOUT_RESULT, correlationId: submit.id }
            } else {
              relay.acknowledge(submit.id, answer(step.ok))
              if (!model.answered) {
                model.answered = true
                if (model.result === null) {
                  model.result = answer(step.ok)
                  if (step.ok) expectedSuccesses += 1
                } else model.late = answer(step.ok)
              }
            }
          }
        }
        await Promise.resolve()
        submits.forEach((submit, index) => {
          const model = expected[index]
          expect(submit.outcomes).toEqual(model?.result === null || model === undefined ? [] : [model.result])
          expect(late.filter(l => l.id === submit.id).map(l => l.result)).toEqual(
            model?.late === null || model === undefined ? [] : [model.late],
          )
        })
        expect(successes).toBe(expectedSuccesses)
      }),
      { numRuns: 2000, examples: [[LATE_TWICE]] },
    )
  })
})
