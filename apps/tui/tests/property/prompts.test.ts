/**
 * Bug class T12: clarify/approval card lifecycle (`notes/bugclasses/desktop-tui-state.md`; ~136
 * fixes in main, e.g. 988d26b569 one clarify call drawn as N cards, 1350c03b72 a withdrawn card
 * came back).
 *
 * Property: whatever order prompts open and close in, with any past frame replayed and fresh
 * resets in between, the cards shown are exactly the prompts opened and not yet closed, each once,
 * oldest first, and a closed card never returns. Run against the terminal UI's session state (`SessionState`,
 * what the prompt card draws from); it was written for the old bundle's `Prompts`, deleted with that bundle.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Event, Prompt, PromptId, SessionId, TurnId } from '@hermes/wire'
import { SessionState } from '../../src/state/session'

const prompt = (n: number): Prompt => ({
  kind: 'approval',
  id: `p${n}` as PromptId,
  turn: 't' as TurnId,
  call: null,
  title: 'dangerous command',
  detail: `rm ${n}`,
  choices: ['once', 'deny'],
  expires_at: null,
})

type Step = { readonly s: 'open' | 'close' | 'replay' | 'reset'; readonly n: number }

describe('prompt cards', () => {
  test('cards are opened minus closed, never resurrected, under replays and resets', () => {
    fc.assert(
      fc.property(
        fc.array(
          fc.record({ s: fc.constantFrom('open', 'close', 'replay', 'reset'), n: fc.nat({ max: 5 }) }),
          {
            maxLength: 40,
          },
        ),
        (steps: Step[]) => {
          const store = new SessionState('s' as SessionId)
          const sent: Event[] = []
          const open: number[] = []
          const closed = new Set<number>()
          for (const step of steps) {
            let event: Event | null = null
            if (step.s === 'open' && !closed.has(step.n) && !open.includes(step.n)) {
              event = { kind: 'prompt.opened', prompt: prompt(step.n) }
              open.push(step.n)
            } else if (step.s === 'close' && open.includes(step.n)) {
              event = {
                kind: 'prompt.closed',
                prompt: `p${step.n}` as PromptId,
                outcome: 'answered',
                reason: null,
              }
              open.splice(open.indexOf(step.n), 1)
              closed.add(step.n)
            } else if (step.s === 'replay' && sent.length > 0) {
              // Any past open or close again; a reset is only ever the first frame of a new follow.
              const past = sent.filter(e => e.kind !== 'reset')
              if (past.length > 0) store.apply(past[step.n % past.length] as Event, 1)
            } else if (step.s === 'reset') {
              event = {
                kind: 'reset',
                state: {
                  session: 's' as SessionId,
                  turn: null,
                  queue: [],
                  held: false,
                  lost: [],
                  prompts: open.map(prompt),
                  last_message: null,
                },
              }
            }
            if (event !== null) {
              store.apply(event, 1)
              sent.push(event)
            }
            expect(store.prompts.map(p => p.id)).toEqual(open.map(n => `p${n}` as PromptId))
          }
        },
      ),
      { numRuns: 2000 },
    )
  })

  test('counterexample shape from main: a replayed open after its close does not bring the card back', () => {
    const store = new SessionState('s' as SessionId)
    const opened: Event = { kind: 'prompt.opened', prompt: prompt(1) }
    store.apply(opened, 1)
    store.apply(
      {
        kind: 'prompt.closed',
        prompt: 'p1' as PromptId,
        outcome: 'withdrawn',
        reason: 'turn_ended',
      },
      1,
    )
    store.apply(opened, 1)
    expect(store.prompts).toEqual([])
  })
})
