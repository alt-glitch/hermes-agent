/**
 * Keys a scenario types, as the bytes an xterm-compatible terminal sends for them. A scenario
 * writes `hello<enter>`; `<lt>` is a literal `<`.
 */

export const KEYS: Readonly<Record<string, string>> = {
  enter: '\r',
  tab: '\t',
  's-tab': '\x1b[Z',
  esc: '\x1b',
  bs: '\x7f',
  del: '\x1b[3~',
  up: '\x1b[A',
  down: '\x1b[B',
  right: '\x1b[C',
  left: '\x1b[D',
  home: '\x1b[H',
  end: '\x1b[F',
  pgup: '\x1b[5~',
  pgdn: '\x1b[6~',
  'a-enter': '\x1b\r',
  'c-a': '\x01',
  'c-c': '\x03',
  'c-d': '\x04',
  'c-e': '\x05',
  'c-j': '\n',
  'c-k': '\x0b',
  'c-l': '\x0c',
  'c-r': '\x12',
  'c-t': '\x14',
  'c-u': '\x15',
  'c-w': '\x17',
  'c-x': '\x18',
  lt: '<',
}

/** Split `text<enter>more` into what to send: literal runs and single keys, in order. */
export function keyStrokes(spec: string): string[] {
  const out: string[] = []
  const pattern = /<([a-z-]+)>/g
  let last = 0
  for (const match of spec.matchAll(pattern)) {
    const name = match[1] ?? ''
    const bytes = KEYS[name]
    if (bytes === undefined) throw new Error(`unknown key <${name}> in ${JSON.stringify(spec)}`)
    for (const char of spec.slice(last, match.index)) out.push(char)
    out.push(bytes)
    last = match.index + match[0].length
  }
  for (const char of spec.slice(last)) out.push(char)
  return out
}

/** A paste as a terminal with bracketed paste on delivers it. */
export function bracketedPaste(text: string): string {
  return `\x1b[200~${text}\x1b[201~`
}
