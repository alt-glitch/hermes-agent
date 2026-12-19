/**
 * The page to read next depends on the runs and the stored rows alone, so a reader asked on every
 * change of the transcript (session/live.ts historyBeforeReader, the live session's refill check)
 * may skip the walk over every message id when neither changed: a streamed delta never changes
 * them. Under the hostile delivery of transcript.prop.test.ts, after every step, the reader answers
 * what historyBefore does, and paging is the same between two steps that kept both.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { historyBefore, historyBeforeReader } from '../../session/live'
import type { Transcript } from '../../transcript/types'
import { paging } from '../../transcript/view'
import { holds } from './support/holds'
import { conversation, simulate } from './support/server-model'
import { hostile, planOf } from './support/transcript-schedule'

describe('history paging read on every change', () => {
  test('the reader answers as historyBefore after every step; paging follows runs and stored rows', () => {
    holds(
      fc.property(conversation, planOf({ resets: true, notices: false }), (spec, plan) => {
        const sim = simulate(spec)
        const read = historyBeforeReader()
        let previous: Transcript | null = null
        hostile(sim, plan, t => {
          expect(read(t)).toBe(historyBefore(t))
          if (previous !== null && previous.runs === t.runs && previous.stored === t.stored) {
            expect(paging(t)).toEqual(paging(previous))
          }
          previous = t
        })
      }),
      400,
    )
  })

  // A hostile delivery changes the stored rows alone only where the answer cannot change (a page
  // merged into runs always gives new runs), so the test above cannot tell the stored check from
  // none. The reader is a cache of exactly two inputs: asked about any sequence of runs and stored
  // rows, mixed across the steps of a delivery, it answers as historyBefore.
  test('the reader caches runs and stored rows: any mix of them across steps reads as historyBefore', () => {
    holds(
      fc.property(
        conversation,
        planOf({ resets: true, notices: false }),
        fc.array(fc.tuple(fc.nat(), fc.nat()), { minLength: 1, maxLength: 60 }),
        (spec, plan, picks) => {
          const steps: Transcript[] = []
          hostile(simulate(spec), plan, t => {
            steps.push(t)
          })
          const read = historyBeforeReader()
          for (const [runs, stored] of picks) {
            const from = steps[runs % steps.length]
            const rows = steps[stored % steps.length]
            if (from === undefined || rows === undefined) return
            const t: Transcript = { ...from, stored: rows.stored }
            expect(read(t)).toBe(historyBefore(t))
          }
        },
      ),
      300,
    )
  })
})
