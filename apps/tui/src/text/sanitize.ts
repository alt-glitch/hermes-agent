/**
 * Untrusted text (model replies, tool output, titles) made safe to draw: no byte of it may reach the
 * terminal as a control. Escape sequences commands commonly print (colours, cursor moves, OSC titles
 * and hyperlinks) are removed whole, keeping the text around them, so a raw OSC 8 link can neither
 * become a link nor hide what follows it (requirements O05, O06). A string sequence (OSC, DCS, APC,
 * PM, SOS) with no terminator before the end of its line loses only its opener: what follows stays
 * visible, and with no opener it cannot form anything (main's 91b539d666). Any other control
 * character becomes its visible picture (U+2400 block); a tab becomes spaces; `\n` stays.
 *
 * No ESC or C1 byte survives, so removing one sequence can never splice the remains into another
 * (main's 31641ff7fc). One pass, linear in the text.
 */

const ESC = 0x1b
const BEL = 0x07
const NL = 0x0a

/** ESC followed by one of these opens a string sequence ended by BEL or ST (ESC \). */
const STRING_7BIT = new Set([
  0x5d /* ] OSC */, 0x50 /* P DCS */, 0x5f /* _ APC */, 0x5e /* ^ PM */, 0x58 /* X SOS */,
])
/** Their 8-bit (C1) forms. */
const STRING_8BIT = new Set([0x9d, 0x90, 0x9f, 0x9e, 0x98])
const CSI_8BIT = 0x9b

function needsWork(text: string): boolean {
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i)
    if ((c < 0x20 && c !== NL) || (c >= 0x7f && c <= 0x9f)) return true
  }
  return false
}

function picture(code: number): string {
  if (code < 0x20) return String.fromCharCode(0x2400 + code)
  if (code === 0x7f) return '␡'
  return '�'
}

/** Where a CSI whose parameters start at `from` ends (exclusive), or -1 if it is cut off. */
function csiEnd(text: string, from: number): number {
  let i = from
  while (i < text.length) {
    const c = text.charCodeAt(i)
    if (c >= 0x40 && c <= 0x7e) return i + 1 // final byte
    if (c < 0x20 || c > 0x3f) return -1 // not a parameter or intermediate byte: cut off
    i++
  }
  return -1
}

/** Where a string sequence whose body starts at `from` ends (exclusive), or -1 if unterminated. */
function stringEnd(text: string, from: number): number {
  for (let i = from; i < text.length; i++) {
    const c = text.charCodeAt(i)
    if (c === BEL || c === 0x9c) return i + 1
    if (c === ESC && text.charCodeAt(i + 1) === 0x5c) return i + 2
    if (c === NL) return -1
  }
  return -1
}

/** How many characters the escape sequence at `i` (an ESC or a C1 introducer) takes, at least 1. */
function sequenceLength(text: string, i: number): number {
  const c = text.charCodeAt(i)
  if (c === CSI_8BIT) {
    const end = csiEnd(text, i + 1)
    return end < 0 ? 1 : end - i
  }
  if (STRING_8BIT.has(c)) {
    const end = stringEnd(text, i + 1)
    return end < 0 ? 1 : end - i
  }
  if (c !== ESC) return 1
  const next = text.charCodeAt(i + 1)
  if (next === 0x5b) {
    const end = csiEnd(text, i + 2)
    return end < 0 ? 2 : end - i
  }
  if (STRING_7BIT.has(next)) {
    const end = stringEnd(text, i + 2)
    return end < 0 ? 2 : end - i
  }
  // ESC, intermediates (0x20-0x2f, as in a charset designation `ESC ( B`), then one final byte.
  let j = i + 1
  while (j < text.length && text.charCodeAt(j) >= 0x20 && text.charCodeAt(j) <= 0x2f) j++
  const final = text.charCodeAt(j)
  if (final >= 0x30 && final <= 0x7e) return j + 1 - i
  return 0 // a lone ESC: drawn as its picture
}

export function sanitize(text: string): string {
  if (!needsWork(text)) return text
  let out = ''
  let i = 0
  while (i < text.length) {
    const c = text.charCodeAt(i)
    if (c === ESC || c === CSI_8BIT || STRING_8BIT.has(c)) {
      const length = sequenceLength(text, i)
      if (length > 0) {
        i += length
        continue
      }
    }
    if (c === 0x09) out += '    '
    else if ((c < 0x20 && c !== NL) || (c >= 0x7f && c <= 0x9f)) out += picture(c)
    else out += text[i]
    i++
  }
  return out
}
