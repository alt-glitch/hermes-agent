/**
 * Terminal requirements K01-K20 (`notes/plans/terminal.md` section 3): what a terminal sends that
 * is typing reaches the draft whole; what it sends that is not typing (replies, reports, chords)
 * never does. Each row types bytes into a real terminal core in front of the shipped UI
 * (`dist/hermes-terminal.js`, see `stacks.ts`), reads the composer off the screen that core drew,
 * then submits the draft and reads what the UI sent to its backend: the draft code point for code
 * point.
 *
 * Multiplexers have limits of their own, which no program behind them can change:
 * - tmux 3.4 and Zellij 0.46 draw an emoji ZWJ sequence as its parts (wider, or cut), so behind
 *   either K19's composer is garbled on screen while the draft is whole: there the row is judged by
 *   what was sent alone.
 * - Zellij 0.46 parses keys itself before the pane sees them: it holds an unterminated paste and
 *   every key after it until an end marker comes (K04), and folds the key after a truncated mouse
 *   report into that report (K10). Those rows are expected to fail behind Zellij (`test.failing`):
 *   if Zellij changes, they turn red and this list shrinks.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { closeCores } from './cores'
import type { MuxName } from './fronts'
import { stacks, withUi, type Stack } from './stacks'

interface Row {
  readonly id: string
  readonly what: string
  /** Bytes typed in order; a number is a pause in milliseconds. */
  readonly input: readonly (string | number)[]
  /** The draft the UI must hold afterwards. */
  readonly draft: string
  /** What the input itself submitted, before the draft. */
  readonly sent?: readonly string[]
}

const ROWS: readonly Row[] = [
  {
    id: 'K01',
    what: 'text + Enter in one write submits (2432e31e2b)',
    input: ['hello\r'],
    draft: '',
    sent: ['hello'],
  },
  {
    id: 'K02',
    what: 'bracketed paste with newlines stays in the draft (7745fa7f92)',
    input: ['\x1b[200~a\nb\x1b[201~'],
    draft: 'a\nb',
  },
  {
    id: 'K03',
    what: 'a paste split across reads stays one paste (669df020d9, 4889361215)',
    input: ['\x1b[200~line1\n', 120, 'line2\x1b[201~'],
    draft: 'line1\nline2',
  },
  {
    id: 'K04',
    what: 'an unterminated bracketed paste stops swallowing keys after a timeout (afb20a1d67, 10ad7006b6)',
    input: ['\x1b[200~abc', 2000, 'x'],
    draft: 'abcx',
  },
  { id: 'K05', what: 'the Ctrl+L byte is never typed (addf694901)', input: ['\x0c'], draft: '' },
  { id: 'K06', what: 'a CSI-u Ctrl chord is never typed (d6a69ea5a3)', input: ['\x1b[108;5u'], draft: '' },
  {
    id: 'K07',
    what: 'CSI-u Shift+letter types the capital (c3ce41645c)',
    input: ['\x1b[114;2u'],
    draft: 'R',
  },
  { id: 'K08', what: 'CSI-u plain key types it', input: ['\x1b[97u'], draft: 'a' },
  { id: 'K09', what: 'modifyOtherKeys Ctrl chord is never typed', input: ['\x1b[27;5;108~'], draft: '' },
  {
    id: 'K10',
    what: 'a split SGR mouse report is reassembled, a truncated one dropped; never typed (f354323547, 01c010e233)',
    input: ['\x1b[<0;10;5', 140, 'M', '\x1b[<35;4', 700, 'ok'],
    draft: 'ok',
  },
  {
    id: 'K11',
    what: 'bursts of motion reports are never typed (cd067ab91e)',
    input: ['\x1b[<35;46;12M\x1b[<35;47;12M\x1b[<35;48;12M'],
    draft: '',
  },
  { id: 'K12', what: 'a DSR cursor report is never typed (2f6a4e099b)', input: ['\x1b[12;40R'], draft: '' },
  {
    id: 'K13',
    what: 'OSC 11/10 colour replies are never typed (cd05498e2c)',
    input: ['\x1b]11;rgb:0000/0000/0000\x1b\\\x1b]10;rgb:ffff/ffff/ffff\x07'],
    draft: '',
  },
  {
    id: 'K14',
    what: 'focus in/out reports are never typed (96e794aa4a)',
    input: ['\x1b[I\x1b[O'],
    draft: '',
  },
  { id: 'K15', what: 'Alt+letter is a chord, not the letter', input: ['\x1bb'], draft: '' },
  {
    id: 'K16',
    what: 'a lone Esc is decided by a timeout; the next key is typed',
    input: ['ab', '\x1b', 300, 'c'],
    draft: 'abc',
  },
  {
    id: 'K17',
    what: 'an IME erase burst recomposes (Vietnamese Telex) (5dec501c6e)',
    input: ['hanh', '\x7f\x7f\x7fạnh'],
    draft: 'hạnh',
  },
  {
    id: 'K18',
    what: 'modified function keys are never typed (65ad5296ea)',
    input: ['\x1b[1;2Q\x1b[15;5~'],
    draft: '',
  },
  {
    id: 'K19',
    what: 'wide CJK, emoji ZWJ and combining marks are typed whole',
    input: ['日本👨‍👩‍👧é'],
    draft: '日本👨‍👩‍👧é',
  },
  {
    id: 'K20',
    what: 'DECRPM and DA replies are never typed',
    input: ['\x1b[?2026;2$y\x1b[?62;22c'],
    draft: '',
  },
]

/** Rows a multiplexer in front of the UI breaks before the UI sees a byte (see above). */
const MUX_LIMITS: Readonly<Record<MuxName, ReadonlySet<string>>> = {
  tmux: new Set(),
  zellij: new Set(['K04', 'K10']),
}

afterAll(closeCores)

describe.each(stacks())('keys in $name', (stack: Stack) => {
  for (const row of ROWS) {
    const name = `${row.id} ${row.what}`
    const limited = stack.mux !== null && MUX_LIMITS[stack.mux].has(row.id)
    ;(limited ? test.failing : test)(
      name,
      async () => {
        await withUi(stack, {}, async ui => {
          await ui.type(...row.input)
          if (!(stack.mux !== null && row.id === 'K19')) expect(await ui.composer()).toBe(row.draft)
          expect(await ui.submit()).toEqual([...(row.sent ?? []), row.draft])
        })
      },
      15_000,
    )
  }
})
