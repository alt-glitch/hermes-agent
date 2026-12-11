/**
 * The kit's rules that decide behavior rather than looks.
 *
 * Confirm (`ui/confirm.ts`): the work runs at most once at a time whatever presses arrive, an
 * answer moves the dialog only when it belongs to the attempt in flight (a late answer from an
 * attempt a reopen reset away changes nothing), and done is reached only by that attempt's
 * success. A machine that starts the work on every press is shown failing the same property.
 *
 * Class lists (`ui/cn.ts`, `ui/kbd.tsx`): a later Tailwind class beats an earlier one of the same
 * property, falsy parts vanish; a keycap is square exactly when it holds one compact key.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { cn } from '../../ui/cn'
import {
  CONFIRM_IDLE,
  confirmBusy,
  confirmStep,
  type ConfirmEvent,
  type ConfirmState,
} from '../../ui/confirm'
import { kbdShapeClass } from '../../ui/kbd'
import { keyboardFocusVisible } from '../../ui/tooltip'
import { holds } from './support/holds'

type Action =
  | { readonly kind: 'press' }
  | { readonly kind: 'answer'; readonly pick: number; readonly ok: boolean }
  | { readonly kind: 'reset' }

const action: fc.Arbitrary<Action> = fc.oneof(
  { weight: 3, arbitrary: fc.constant({ kind: 'press' as const }) },
  {
    weight: 3,
    arbitrary: fc.record({ kind: fc.constant('answer' as const), pick: fc.nat(), ok: fc.boolean() }),
  },
  { weight: 1, arbitrary: fc.constant({ kind: 'reset' as const }) },
)

type Step = typeof confirmStep

/** Drives a machine through user actions; returns the first broken rule, or null. */
const replay = (step: Step, actions: readonly Action[]): string | null => {
  let state: ConfirmState = CONFIRM_IDLE
  let next = 0
  // Attempts started and not yet answered; `live` is the one the dialog still waits for.
  const outstanding: number[] = []
  let live: number | null = null
  for (const a of actions) {
    let event: ConfirmEvent
    if (a.kind === 'press') {
      next += 1
      event = { kind: 'confirm', attempt: next }
    } else if (a.kind === 'reset') {
      event = { kind: 'reset' }
    } else {
      if (outstanding.length === 0) continue
      const [attempt] = outstanding.splice(a.pick % outstanding.length, 1)
      if (attempt === undefined) continue
      event = a.ok
        ? { kind: 'succeeded', attempt }
        : { kind: 'failed', attempt, message: `failed ${attempt}` }
    }
    const before = state
    const result = step(state, event)
    state = result.state
    switch (event.kind) {
      case 'confirm':
        if (result.run) {
          if (live !== null) return `attempt ${event.attempt} started while ${live} was running`
          live = event.attempt
          outstanding.push(event.attempt)
        }
        break
      case 'succeeded':
      case 'failed':
        if (event.attempt === live) {
          live = null
          const expected = event.kind === 'succeeded' ? 'done' : 'idle'
          if (state.kind !== expected) return `answer of the live attempt led to ${state.kind}`
        } else if (state !== before) {
          return `a stale answer from attempt ${event.attempt} moved the dialog`
        }
        break
      case 'reset':
        live = null
        if (state.kind !== 'idle' || state.error !== null) return 'a reset left a beat behind'
        break
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
    if (confirmBusy(state) !== (state.kind !== 'idle')) return 'busy disagrees with the state'
    if (state.kind === 'saving' && state.attempt !== live) return 'saving names an attempt nobody waits for'
  }
  return null
}

/** The bug the machine exists to prevent: every press starts the work. */
const startsOnEveryPress: Step = (state, event) =>
  event.kind === 'confirm'
    ? { state: { kind: 'saving', attempt: event.attempt }, run: true }
    : confirmStep(state, event)

describe('confirm', () => {
  test('the work runs once at a time and only its own answer moves the dialog', () => {
    holds(
      fc.property(fc.array(action, { maxLength: 40 }), actions => {
        expect(replay(confirmStep, actions)).toBeNull()
      }),
      500,
    )
  })

  test('a machine that starts the work on every press breaks the rule', () => {
    expect(() =>
      holds(
        fc.property(fc.array(action, { maxLength: 40 }), actions => {
          expect(replay(startsOnEveryPress, actions)).toBeNull()
        }),
        500,
      ),
    ).toThrow()
  })
})

const SPACING = ['px-0', 'px-1', 'px-2', 'px-2.5', 'px-3', 'px-[3px]'] as const

describe('class lists', () => {
  test('the last class of a property wins and falsy parts vanish', () => {
    holds(
      fc.property(
        fc.array(fc.constantFrom(...SPACING), { minLength: 1, maxLength: 5 }),
        fc.array(fc.constantFrom(false, null, undefined, ''), { maxLength: 3 }),
        (paddings, nothing) => {
          const last = paddings.at(-1)
          expect(cn('flex', ...nothing, ...paddings, ...nothing)).toBe(`flex ${last}`)
        },
      ),
      200,
    )
  })

  test('a keycap is square exactly when it holds one compact key', () => {
    const compact = fc.constantFrom('K', 'n', '7', '⌘', '⇧', '↵', '/', '?', 'Ж', 'ك')
    const long = fc.constantFrom('Ctrl', 'Shift', 'Alt', 'Esc', 'Tab', 'F12', 'Space')
    holds(
      fc.property(compact, long, fc.constantFrom('sm' as const, 'md' as const), (key, word, size) => {
        expect(kbdShapeClass(key, size)).toMatch(/^size-\[[\d.]+rem\] px-0$/)
        expect(kbdShapeClass(word, size)).toMatch(/^h-\[[\d.]+rem\] min-w-\[[\d.]+rem\] px-/)
      }),
      100,
    )
  })
})

/** An element whose focus ring shows or not. */
const element = (focusVisible: boolean): { matches(selector: string): boolean } => ({
  matches: (selector: string) => selector === ':focus-visible' && focusVisible,
})

describe('tooltip focus gate', () => {
  // Focus opens a tip only for a keyboard focus ring: a menu giving focus back to its trigger after
  // a mouse pick leaves `:focus-visible` matching, and the tip must still stay shut.
  test('focus opens a tip exactly when the last input was the keyboard and the ring shows', () => {
    holds(
      fc.property(
        fc.constantFrom('keyboard' as const, 'pointer' as const),
        fc.boolean(),
        (modality, ring) => {
          expect(keyboardFocusVisible(element(ring), modality)).toBe(modality === 'keyboard' && ring)
        },
      ),
      50,
    )
  })
})
