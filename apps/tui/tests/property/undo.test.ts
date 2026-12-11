/**
 * Composer undo/redo (`INVENTORY.md` §5.2: Ctrl+Z, Ctrl+Y / Ctrl+Shift+Z). Main keeps one snapshot
 * per edit that changed the text (`ui-tui/src/components/textInput.tsx` `commit`/`swap`), so:
 *
 * - undoing every edit of any sequence gives back the draft it started from (cursor moves are not
 *   edits, so the cursor comes back to where the first edit was made, as in main);
 * - undo then redo is the identity, at any point;
 * - an edit after an undo drops what could be redone.
 *
 * The broken variant (redo stack kept across a new edit, so redo resurrects a dead branch) fails
 * the third property; the log is `_refs/tmp/tui/broken/undo-keeps-redo.log`.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { Draft, type PasteRules } from '../../src/model/composer'

const RULES: PasteRules = { lines: 3, chars: 40 }

type Op =
  | { readonly op: 'type'; readonly text: string }
  | { readonly op: 'paste'; readonly text: string }
  | {
      readonly op:
        | 'left'
        | 'right'
        | 'home'
        | 'end'
        | 'backspace'
        | 'delete'
        | 'deleteWord'
        | 'killStart'
        | 'killEnd'
        | 'expand'
        | 'wordLeft'
    }

const opArb: fc.Arbitrary<Op> = fc.oneof(
  fc.record({
    op: fc.constant('type' as const),
    text: fc.constantFrom('a', 'hello ', ' ', 'é', '😀', '\n', 'xy z'),
  }),
  fc.record({
    op: fc.constant('paste' as const),
    text: fc.constantFrom('short', 'one\ntwo\nthree\nfour', 'x'.repeat(45)),
  }),
  fc.record({
    op: fc.constantFrom(
      'left',
      'right',
      'home',
      'end',
      'backspace',
      'delete',
      'deleteWord',
      'killStart',
      'killEnd',
      'expand',
      'wordLeft',
    ),
  }),
)

function apply(draft: Draft, op: Op): void {
  switch (op.op) {
    case 'type':
      draft.insert(op.text)
      return
    case 'paste':
      draft.paste(op.text, RULES)
      return
    case 'left':
      draft.left()
      return
    case 'right':
      draft.right()
      return
    case 'home':
      draft.home()
      return
    case 'end':
      draft.end()
      return
    case 'backspace':
      draft.backspace()
      return
    case 'delete':
      draft.deleteForward()
      return
    case 'deleteWord':
      draft.deleteWordBack()
      return
    case 'killStart':
      draft.killToLineStart()
      return
    case 'killEnd':
      draft.killToLineEnd()
      return
    case 'expand':
      draft.toggleChip()
      return
    case 'wordLeft':
      draft.wordLeft()
  }
}

const state = (d: Draft) => ({ text: d.text(), view: [...d.view()], cursor: d.cursor })

describe('composer undo', () => {
  test('undoing every edit gives back the start', () => {
    fc.assert(
      fc.property(fc.string({ maxLength: 12 }), fc.array(opArb, { maxLength: 40 }), (start, ops) => {
        const draft = new Draft()
        draft.set(start)
        const before = { text: draft.text(), view: [...draft.view()] }
        for (const op of ops) apply(draft, op)
        while (draft.undo());
        expect({ text: draft.text(), view: [...draft.view()] }).toEqual(before)
      }),
    )
  })

  test('undo then redo is the identity, at any point', () => {
    fc.assert(
      fc.property(
        fc.array(opArb, { maxLength: 30 }),
        fc.array(opArb, { maxLength: 10 }),
        fc.nat({ max: 8 }),
        (prefix, suffix, undos) => {
          const draft = new Draft()
          for (const op of prefix) apply(draft, op)
          // Some undos first, so redo has something to restore and the identity holds mid-history.
          for (let i = 0; i < undos; i++) draft.undo()
          for (const op of suffix) apply(draft, op)
          const here = state(draft)
          if (draft.undo()) {
            draft.redo()
            expect(state(draft)).toEqual(here)
          }
        },
      ),
    )
  })

  test('an edit after an undo leaves nothing to redo', () => {
    fc.assert(
      fc.property(
        fc.array(opArb, { minLength: 1, maxLength: 20 }),
        fc.constantFrom('q', 'zz'),
        (ops, typed) => {
          const draft = new Draft()
          for (const op of ops) apply(draft, op)
          draft.undo()
          draft.insert(typed)
          const here = state(draft)
          expect(draft.redo()).toBe(false)
          expect(state(draft)).toEqual(here)
        },
      ),
    )
  })

  test("main's screens: Ctrl+W, Ctrl+Z, Ctrl+Y, then one key per undo (judge scenario undo)", () => {
    const draft = new Draft()
    for (const char of 'hello brave new world') draft.insert(char)
    draft.deleteWordBack()
    expect(draft.text()).toBe('hello brave new ')
    draft.undo()
    expect(draft.text()).toBe('hello brave new world')
    draft.redo()
    expect(draft.text()).toBe('hello brave new ')
    draft.undo()
    draft.undo()
    draft.undo()
    expect(draft.text()).toBe('hello brave new wor')
  })
})
