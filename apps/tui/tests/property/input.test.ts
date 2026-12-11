/**
 * Bug class: TUI input, paste and key handling (`notes/bugclasses/desktop-tui-state.md` T23, and
 * the ~131 composer/paste/key fixes it counts: 10ad7006b6 paste watchdog, f511fbaba3 keys after a
 * CSI-u Enter in the same read, c9fe50f39d stale echo flushes).
 *
 * Property: a byte stream made of keys, escape sequences, multi-byte and astral characters and
 * bracketed pastes (which may hold escapes and newlines) parses to the same events however it is
 * cut into chunks, and those events are the ones the stream encodes, in order. Pastes keep their
 * order relative to each other and to the keys around them.
 *
 * And what time decides (terminal requirements K04, K07, K10; main's afb20a1d67, c3ce41645c,
 * f354323547): a sequence cut by one idle (a stalled loop, a slow read) still joins its rest; a
 * sequence cut and idled twice is dropped, and none of its bytes is ever typed; a paste whose end
 * marker never comes is delivered at the idle and the keys after it are keys again; a CSI-u or
 * modifyOtherKeys Shift+letter types the capital.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { InputParser, key, type InputEvent } from '../../src/term/input'

interface Atom {
  readonly bytes: string
  readonly events: readonly InputEvent[]
  /** The stream must go idle after this atom (a lone Esc is told apart from a sequence by time). */
  readonly idle?: boolean
}

const printable = fc
  .oneof(
    fc.constantFrom('a', 'Z', '7', ' ', '/', '[', 'O', '~', ';'),
    fc.constantFrom('é', 'ß', '中', '😀', '👍🏽', '𝔘', '\u{10FFFF}'),
    fc.string({ unit: 'binary', minLength: 1, maxLength: 1 }).filter(c => c >= ' ' && c !== '\x7f'),
  )
  .chain(text => fc.constant([...text]))
  .map(chars => chars.map((c): Atom => ({ bytes: c, events: [key('char', { text: c })] })))

const named: fc.Arbitrary<Atom[]> = fc
  .constantFrom<Atom>(
    { bytes: '\r', events: [key('enter')] },
    { bytes: '\t', events: [key('tab')] },
    { bytes: '\x7f', events: [key('backspace')] },
    { bytes: '\x03', events: [key('char', { ctrl: true, text: 'c' })] },
    { bytes: '\x1b[A', events: [key('up')] },
    { bytes: '\x1b[1;5D', events: [key('left', { ctrl: true })] },
    { bytes: '\x1bOB', events: [key('down')] },
    { bytes: '\x1b[5~', events: [key('pageup')] },
    { bytes: '\x1b[3;2~', events: [key('delete', { shift: true })] },
    { bytes: '\x1b[Z', events: [key('tab', { shift: true })] },
    { bytes: '\x1b[13;2u', events: [key('enter', { shift: true })] },
    { bytes: '\x1b[97;5u', events: [key('char', { ctrl: true, text: 'a' })] },
    { bytes: '\x1b[27;2;13~', events: [key('enter', { shift: true })] },
    { bytes: '\x1b\r', events: [key('enter', { alt: true })] },
    { bytes: '\x1bx', events: [key('char', { alt: true, text: 'x' })] },
    { bytes: '\x1b', events: [key('escape')], idle: true },
    {
      bytes: '\x1b[<64;10;5M',
      events: [
        { kind: 'mouse', action: 'wheel-up', button: 0, x: 9, y: 4, shift: false, alt: false, ctrl: false },
      ],
    },
    { bytes: '\x1b[I', events: [{ kind: 'focus', focused: true }] },
    { bytes: '\x1b[?62;22c', events: [{ kind: 'reply', what: 'attributes', body: '62;22' }] },
    {
      bytes: '\x1b]11;rgb:0000/0000/0000\x1b\\',
      events: [{ kind: 'reply', what: 'osc', body: '11;rgb:0000/0000/0000' }],
    },
  )
  .map(atom => [atom])

const pasteBody = fc
  .array(
    fc.oneof(
      fc.constantFrom('line\n', 'cr\r', 'crlf\r\n', '\x1b[A', '\x1b', '😀', '中', '\t', '[201', '~'),
      fc.string({ maxLength: 4 }),
    ),
    { maxLength: 8 },
  )
  .map(parts => parts.join(''))
  .filter(body => !`${body}\x1b[201~`.slice(0, -1).includes('\x1b[201~')) // the end marker ends a paste by definition

const paste: fc.Arbitrary<Atom[]> = pasteBody.map(body => [
  { bytes: `\x1b[200~${body}\x1b[201~`, events: [{ kind: 'paste', text: body.replace(/\r\n?/g, '\n') }] },
])

const stream = fc.array(fc.oneof(printable, named, paste), { maxLength: 25 }).map(groups => groups.flat())

/** Each segment ends where the stream goes idle; `idle()` runs after it. */
function segments(atoms: readonly Atom[]): { bytes: Uint8Array; expected: InputEvent[] }[] {
  const out: { bytes: Uint8Array; expected: InputEvent[] }[] = []
  let text = ''
  let expected: InputEvent[] = []
  for (const atom of atoms) {
    text += atom.bytes
    expected.push(...atom.events)
    if (atom.idle) {
      out.push({ bytes: new TextEncoder().encode(text), expected })
      text = ''
      expected = []
    }
  }
  out.push({ bytes: new TextEncoder().encode(text), expected })
  return out
}

function encode(text: string): Uint8Array {
  return new TextEncoder().encode(text)
}

function cut(bytes: Uint8Array, points: readonly number[]): Uint8Array[] {
  const at = [...new Set(points.map(p => p % (bytes.length + 1)))].toSorted((a, b) => a - b)
  const pieces: Uint8Array[] = []
  let start = 0
  for (const point of at) {
    pieces.push(bytes.slice(start, point))
    start = point
  }
  pieces.push(bytes.slice(start))
  return pieces
}

function parse(parser: InputParser, pieces: readonly Uint8Array[]): InputEvent[] {
  return [...pieces.flatMap(piece => parser.feed(piece)), ...parser.idle()]
}

describe('input parser', () => {
  test('any chunking parses to the events the stream encodes', () => {
    fc.assert(
      fc.property(stream, fc.array(fc.nat(), { maxLength: 12 }), (atoms, points) => {
        const parser = new InputParser()
        for (const segment of segments(atoms)) {
          expect(parse(parser, cut(segment.bytes, points))).toEqual(segment.expected)
        }
      }),
      { numRuns: 2000 },
    )
  })

  test('byte by byte equals whole', () => {
    fc.assert(
      fc.property(stream, atoms => {
        for (const segment of segments(atoms)) {
          const whole = parse(new InputParser(), [segment.bytes])
          const bytes = [...segment.bytes].map(b => Uint8Array.of(b))
          expect(parse(new InputParser(), bytes)).toEqual(whole)
        }
      }),
      { numRuns: 500 },
    )
  })

  test('text fed with a surrogate pair split across calls keeps the character whole', () => {
    const parser = new InputParser()
    const emoji = '😀'
    const events = [...parser.feedText(`a${emoji.slice(0, 1)}`), ...parser.feedText(`${emoji.slice(1)}b`)]
    expect(events).toEqual([
      key('char', { text: 'a' }),
      key('char', { text: emoji }),
      key('char', { text: 'b' }),
    ])
  })

  test('counterexample: a paste end marker split over two reads still ends the paste', () => {
    const parser = new InputParser()
    const events = [...parser.feed(encode('\x1b[200~one\ntwo\x1b[20')), ...parser.feed(encode('1~x'))]
    expect(events).toEqual([{ kind: 'paste', text: 'one\ntwo' }, key('char', { text: 'x' })])
  })

  test('one idle at any cut inside a sequence keeps it whole (K10)', () => {
    fc.assert(
      fc.property(stream, fc.array(fc.nat(), { maxLength: 12 }), (atoms, points) => {
        for (const segment of segments(atoms)) {
          const parser = new InputParser()
          const events: InputEvent[] = []
          for (const piece of cut(segment.bytes, points)) {
            events.push(...parser.feed(piece))
            if (parser.pending === 'sequence') events.push(...parser.idle())
          }
          events.push(...parser.idle())
          expect(events).toEqual(segment.expected)
        }
      }),
      { numRuns: 1000 },
    )
  })

  const sequences = fc.constantFrom<string>(
    '\x1b[<0;10;5M',
    '\x1b[<35;46;12M',
    '\x1b[12;40R',
    '\x1b]11;rgb:0000/0000/0000\x1b\\',
    '\x1b[?62;22c',
    '\x1b[1;5D',
    '\x1b[27;5;108~',
    '\x1b[114;2u',
    '\x1bP>|xterm\x1b\\',
    '\x1b[Mabc',
  )

  test('a sequence cut off and idled twice is dropped, never typed; the next key is typed (K10)', () => {
    fc.assert(
      fc.property(
        sequences.chain(seq => fc.tuple(fc.constant(seq), fc.integer({ min: 3, max: seq.length - 1 }))),
        ([seq, at]) => {
          const parser = new InputParser()
          const events = [...parser.feedText(seq.slice(0, at)), ...parser.idle(), ...parser.idle()]
          expect(events).toEqual([])
          expect(parser.feedText('x')).toEqual([key('char', { text: 'x' })])
        },
      ),
      { numRuns: 300, examples: [[['\x1b[<0;10;5M', 9]]] },
    )
  })

  test('a paste with no end marker is delivered at the idle, and keys follow (K04)', () => {
    fc.assert(
      fc.property(pasteBody, body => {
        const parser = new InputParser()
        const events = [...parser.feedText(`\x1b[200~${body}`), ...parser.idle(), ...parser.feedText('x')]
        const pasted = body.replace(/\r\n?/g, '\n')
        expect(events).toEqual([
          ...(pasted === '' ? [] : [{ kind: 'paste' as const, text: pasted }]),
          key('char', { text: 'x' }),
        ])
      }),
      { examples: [['abc']] },
    )
  })

  test('CSI-u and modifyOtherKeys Shift+letter type the capital; with Ctrl it stays a chord (K07)', () => {
    fc.assert(
      fc.property(fc.integer({ min: 0x61, max: 0x7a }), code => {
        const lower = String.fromCharCode(code)
        const upper = lower.toUpperCase()
        for (const bytes of [
          `\x1b[${code};2u`,
          `\x1b[27;2;${code}~`,
          `\x1b[${code}:${upper.charCodeAt(0)};2u`,
        ])
          expect(new InputParser().feedText(bytes)).toEqual([key('char', { text: upper, shift: true })])
        expect(new InputParser().feedText(`\x1b[${code};6u`)).toEqual([
          key('char', { text: lower, shift: true, ctrl: true }),
        ])
      }),
      { examples: [[0x72]] },
    )
  })
})
