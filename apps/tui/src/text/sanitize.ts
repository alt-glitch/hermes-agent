/**
 * Untrusted text (model replies, tool output, titles) made safe to draw: no byte of it may reach the
 * terminal as a control. Escape sequences that commands commonly print (colours, cursor moves, OSC
 * titles and hyperlinks) are removed whole, keeping the text around them, so a raw OSC 8 link can
 * neither become a link nor hide what follows it (requirements O05, O06). Any other control
 * character becomes its visible picture (U+2400 block); a tab becomes spaces; `\n` stays.
 */

// CSI (ESC [ params final), OSC (ESC ] ... BEL or ST, or unterminated up to the end of the line),
// other two-byte escapes (ESC followed by one byte in 0x40-0x5F or a charset designator).
// oxlint-disable-next-line no-control-regex -- finding control characters is this module's job
const SEQUENCE = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|\x1b[()][0-9A-Za-z]|\x1b[@-Z\\-_]|\x9b[0-?]*[ -/]*[@-~]|\x9d[^\x07\n]*\x07?/g
// oxlint-disable-next-line no-control-regex -- finding control characters is this module's job
const CONTROL = /[\x00-\x08\x0b-\x1f\x7f\x80-\x9f]/g

function picture(c: string): string {
  const code = c.charCodeAt(0)
  if (code < 0x20) return String.fromCharCode(0x2400 + code)
  if (code === 0x7f) return '␡'
  return '�'
}

export function sanitize(text: string): string {
  // oxlint-disable-next-line no-control-regex -- finding control characters is this module's job
  if (!/[\x00-\x08\x0b-\x1f\x7f-\x9f\t]/.test(text)) return text
  return text.replace(SEQUENCE, '').replace(/\t/g, '    ').replace(CONTROL, picture)
}
