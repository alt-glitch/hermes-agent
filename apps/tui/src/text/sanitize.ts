/**
 * Untrusted text (model replies, tool output, titles) made safe to draw: no byte of it may reach the
 * terminal as a control. Escape sequences that commands commonly print (colours, cursor moves, OSC
 * titles and hyperlinks) are removed whole, keeping the text around them, so a raw OSC 8 link can
 * neither become a link nor hide what follows it (requirements O05, O06). Any other control
 * character becomes its visible picture (U+2400 block); a tab becomes spaces; `\n` stays.
 */

const ESC = 0x1b
const BEL = 0x07

function isControl(code: number): boolean {
  return (code < 0x20 && code !== 0x0a) || (code >= 0x7f && code <= 0x9f)
}

function picture(code: number): string {
  if (code < 0x20) return String.fromCharCode(0x2400 + code)
  if (code === 0x7f) return '␡'
  return '�'
}

/** Where the escape sequence starting at `i` (an ESC, CSI or OSC byte) ends (exclusive). */
function sequenceEnd(text: string, i: number): number {
  const c = text.charCodeAt(i)
  const csi = c === 0x9b || (c === ESC && text[i + 1] === '[')
  const osc = c === 0x9d || (c === ESC && text[i + 1] === ']')
  let j = c === ESC && (csi || osc) ? i + 2 : i + 1
  if (csi) {
    while (j < text.length) {
      const k = text.charCodeAt(j++)
      if (k >= 0x40 && k <= 0x7e) return j
    }
    return j
  }
  if (osc) {
    // ends at BEL or ST (ESC \) before the line ends; an unterminated one loses only its opener, so
    // nothing after it is hidden (O05)
    const opener = j
    while (j < text.length) {
      const k = text.charCodeAt(j)
      if (k === BEL) return j + 1
      if (k === ESC) return text[j + 1] === '\\' ? j + 2 : opener
      if (k === 0x0a) return opener
      j++
    }
    return opener
  }
  if (c === ESC && (text[i + 1] === '(' || text[i + 1] === ')')) return Math.min(text.length, i + 3)
  const next = text.charCodeAt(i + 1)
  if (c === ESC && next >= 0x40 && next <= 0x5f) return i + 2
  return i + 1
}

export function sanitize(text: string): string {
  let clean = true
  for (let i = 0; i < text.length && clean; i++) {
    const c = text.charCodeAt(i)
    if (isControl(c) || c === 0x09) clean = false
  }
  if (clean) return text
  let out = ''
  for (let i = 0; i < text.length;) {
    const c = text.charCodeAt(i)
    if (c === ESC || c === 0x9b || c === 0x9d) {
      const end = sequenceEnd(text, i)
      if (c === ESC && end === i + 1) out += picture(c)
      i = end
    } else if (c === 0x09) {
      out += '    '
      i++
    } else {
      out += isControl(c) ? picture(c) : (text[i] ?? '')
      i++
    }
  }
  return out
}
