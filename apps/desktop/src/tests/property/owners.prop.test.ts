/**
 * T13: identity keys are qualified by owner (notes/bugclasses/desktop-tui-state.md). Session ids
 * are unique only within one profile's store on one machine, so two owners may hold the same id.
 *
 * - `refKey` is injective: two refs share a key only when they are the same session.
 * - Non-interference: two owners whose session ids collide edit, send and re-home drafts in any
 *   interleaving; each owner's saved drafts equal what the same actions give when it runs alone.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { emptyDraft, insertText, outgoing } from '../../composer/draft'
import { createDrafts, createDraftSlot, type DraftSlot } from '../../composer/drafts'
import { memoryKeyValue, type KeyValue } from '../../core/kv'
import { owner, refKey, sameRef, sessionRef, type Owner } from '../../core/ids'
import { holds } from './support/holds'

const part = fc.string({
  unit: fc.constantFrom('a', 'b', '/', '%', '2', 'F', ':', '-'),
  minLength: 1,
  maxLength: 5,
})
const anyOwner = fc
  .tuple(part, part)
  .map(([c, p]) => owner(c, p.replace(/[^a-z0-9_-]/g, 'x').replace(/^[-_]/, 'x')))
const ref = fc.tuple(anyOwner, part).map(([o, id]) => sessionRef(o, id))

type Action =
  | { readonly kind: 'type'; readonly text: string }
  | { readonly kind: 'send' }
  | { readonly kind: 'open'; readonly id: number }

const action: fc.Arbitrary<Action> = fc.oneof(
  fc.record({ kind: fc.constant('type' as const), text: fc.constantFrom('h', 'i', ' ') }),
  fc.constant<Action>({ kind: 'send' }),
  fc.record({ kind: fc.constant('open' as const), id: fc.nat(2) }),
)

/** One owner's composer: which of its chats is open, typed into through a draft slot. */
const runner = (kv: KeyValue, who: Owner) => {
  const drafts = createDrafts(kv)
  const keyOf = (id: number): string => refKey(sessionRef(who, `chat-${id}`))
  let slot: DraftSlot = createDraftSlot(drafts, keyOf(0))
  return {
    apply: (a: Action): void => {
      if (a.kind === 'type') slot.edit(insertText(slot.shown(), outgoing(slot.shown()).text.length, a.text))
      else if (a.kind === 'send') slot.send()
      else {
        slot.close()
        slot = createDraftSlot(drafts, keyOf(a.id))
      }
    },
    saved: (): (string | null)[] =>
      [0, 1, 2].map(id => {
        const draft = drafts.read(keyOf(id))?.draft ?? null
        return draft === null ? null : outgoing(draft).text
      }),
  }
}

describe('owners', () => {
  test('refKey names one session: equal keys only for the same owner and id', () => {
    holds(
      fc.property(ref, ref, (a, b) => {
        expect(refKey(a) === refKey(b)).toBe(sameRef(a, b))
      }),
      2000,
    )
  })

  test('two owners with colliding session ids never change each other’s drafts', () => {
    const a = owner('local', 'default')
    const b = owner('remote-1', 'default')
    holds(
      fc.property(fc.array(fc.tuple(fc.boolean(), action), { maxLength: 40 }), steps => {
        const shared = memoryKeyValue()
        const together = { a: runner(shared, a), b: runner(shared, b) }
        const alone = { a: runner(memoryKeyValue(), a), b: runner(memoryKeyValue(), b) }
        for (const [first, step] of steps) {
          ;(first ? together.a : together.b).apply(step)
          ;(first ? alone.a : alone.b).apply(step)
        }
        expect(together.a.saved()).toEqual(alone.a.saved())
        expect(together.b.saved()).toEqual(alone.b.saved())
      }),
      500,
    )
  })

  test('counterexample shape: the same id on two machines is two drafts', () => {
    const kv = memoryKeyValue()
    const drafts = createDrafts(kv)
    const here = refKey(sessionRef(owner('local', 'default'), 's1'))
    const there = refKey(sessionRef(owner('box', 'default'), 's1'))
    drafts.write(here, insertText(emptyDraft, 0, 'mine'))
    drafts.write(there, insertText(emptyDraft, 0, 'theirs'))
    const text = (key: string): string | null => {
      const draft = drafts.read(key)?.draft ?? null
      return draft === null ? null : outgoing(draft).text
    }
    expect([text(here), text(there)]).toEqual(['mine', 'theirs'])
  })
})
