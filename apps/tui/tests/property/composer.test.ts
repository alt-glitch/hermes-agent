/**
 * Bug class T23: composer chips located by label text (`notes/bugclasses/desktop-tui-state.md`;
 * ~131 composer/paste fixes in main, e.g. a776809ad8 a paste in flight lost to a sibling paste,
 * 220659d8fa chips on an earlier line lost on the next keystroke).
 *
 * Property: after any sequence of typing, pastes (big ones collapse to chips; pastes share their
 * first and last characters so labels collide), cursor moves, deletions and chip expansion, the
 * text sent equals the on-screen draft with every chip expanded where it sits, and pastes keep the
 * order the screen shows.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { chipLabel, Draft, type PasteRules } from '../../src/model/composer'

type Token = { readonly g: string } | { readonly chip: string }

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
        | 'expand'
        | 'wordLeft'
        | 'killStart'
    }

const RULES: PasteRules = { lines: 3, chars: 40 }
const EDGE = 'Traceback (most recent call last):\n'
const TAIL = '\nValueError: something went wrong here'

const opArb: fc.Arbitrary<Op> = fc.oneof(
  fc.record({ op: fc.constant('type' as const), text: fc.constantFrom('a', 'b c', ' ', 'é', '😀', '\n') }),
  fc.record({
    op: fc.constant('paste' as const),
    text: fc.oneof(
      fc.constantFrom('short', 'two\nlines'),
      fc.nat({ max: 99 }).map(n => `${EDGE}  line ${n}\n  more ${n}${TAIL}`),
    ),
  }),
  fc.record({
    op: fc.constantFrom(
      'left',
      'right',
      'home',
      'end',
      'backspace',
      'delete',
      'expand',
      'wordLeft',
      'killStart',
    ),
  }),
)

/** A model of the screen: tokens and a cursor, chips as opaque tokens. */
class Model {
  tokens: Token[] = []
  at = 0
  private isChip(t: Token | undefined): t is { chip: string } {
    return t !== undefined && 'chip' in t
  }
  private g(t: Token | undefined): string | null {
    return t !== undefined && 'g' in t ? t.g : null
  }
  apply(op: Op, draft: Draft): void {
    switch (op.op) {
      case 'type': {
        const add = [...new Intl.Segmenter('en', { granularity: 'grapheme' }).segment(op.text)].map(s => ({
          g: s.segment,
        }))
        this.tokens.splice(this.at, 0, ...add)
        this.at += add.length
        draft.insert(op.text)
        return
      }
      case 'paste': {
        const big = op.text.split('\n').length >= RULES.lines || [...op.text].length >= RULES.chars
        if (!big) {
          this.apply({ op: 'type', text: op.text }, new Draft())
          draft.paste(op.text, RULES)
          return
        }
        const out: Token[] = []
        const before = this.g(this.tokens[this.at - 1])
        const after = this.g(this.tokens[this.at])
        if (this.at > 0 && before !== ' ' && before !== '\n') out.push({ g: ' ' })
        out.push({ chip: op.text })
        if (this.at < this.tokens.length && after !== ' ' && after !== '\n') out.push({ g: ' ' })
        this.tokens.splice(this.at, 0, ...out)
        this.at += out.length
        draft.paste(op.text, RULES)
        return
      }
      case 'left':
        this.at = Math.max(0, this.at - 1)
        draft.left()
        return
      case 'right':
        this.at = Math.min(this.tokens.length, this.at + 1)
        draft.right()
        return
      case 'backspace':
        if (this.at > 0) this.tokens.splice(--this.at, 1)
        draft.backspace()
        return
      case 'delete':
        this.tokens.splice(this.at, 1)
        draft.deleteForward()
        return
      case 'expand': {
        let i = this.at - 1
        while (i >= 0 && !this.isChip(this.tokens[i])) i--
        if (i < 0) i = this.tokens.findLastIndex(t => this.isChip(t))
        const chip = this.tokens[i]
        if (this.isChip(chip)) {
          const add = [...new Intl.Segmenter('en', { granularity: 'grapheme' }).segment(chip.chip)].map(
            s => ({ g: s.segment }),
          )
          this.tokens.splice(i, 1, ...add)
          if (this.at > i) this.at += add.length - 1
        }
        draft.toggleChip()
        return
      }
      case 'home':
      case 'end':
      case 'wordLeft':
      case 'killStart': {
        // Line-relative and word moves: follow the draft's cursor, then check the text is untouched.
        const before = draft.text()
        if (op.op === 'home') draft.home()
        if (op.op === 'end') draft.end()
        if (op.op === 'wordLeft') draft.wordLeft()
        if (op.op === 'killStart') {
          const end = draft.cursor
          draft.home()
          const start = draft.cursor
          draft.end()
          while (draft.cursor > end) draft.left()
          draft.killToLineStart()
          this.tokens.splice(start, end - start)
          this.at = start
          return
        }
        expect(draft.text()).toBe(before)
        this.at = draft.cursor
      }
    }
  }
  sent(): string {
    return this.tokens.map(t => ('chip' in t ? t.chip : t.g)).join('')
  }
}

describe('composer chips', () => {
  test('sent text is the screen with chips expanded in place, pastes in screen order', () => {
    fc.assert(
      fc.property(fc.array(opArb, { maxLength: 30 }), ops => {
        const draft = new Draft()
        const model = new Model()
        for (const op of ops) {
          model.apply(op, draft)
          expect(draft.cursor).toBe(model.at)
          expect(draft.text()).toBe(model.sent())
          const screenChips = draft.view().flatMap(u => (typeof u === 'object' ? [u.text] : []))
          expect(screenChips).toEqual(model.tokens.flatMap(t => ('chip' in t ? [t.chip] : [])))
        }
      }),
      { numRuns: 2000 },
    )
  })

  test('counterexample from main (t.ts): equal labels, A at the end then B at the start', () => {
    const a = `${EDGE}  line 1\n  more 1${TAIL}`
    const b = `${EDGE}  line 2\n  more 2${TAIL}`
    expect(chipLabel(a)).toBe(chipLabel(b))
    const draft = new Draft()
    draft.insert('see')
    draft.paste(a, RULES)
    draft.home()
    draft.paste(b, RULES)
    expect(draft.text()).toBe(`${b} see ${a}`)
  })
})
