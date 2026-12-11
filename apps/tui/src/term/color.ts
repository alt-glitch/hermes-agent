/**
 * How many colours the terminal shows, decided once at start from the environment and passed to
 * whatever writes SGR, and the colour codes for a `#rrggbb` at that depth.
 *
 * Why not always 24-bit: Terminal.app before macOS 26 has no RGB SGR and reads the `2` of
 * `38;2;r;g;b` as SGR 2, leaving later text dim (main's 2725d3225b, 4cc6da84a1); `NO_COLOR` asks
 * for no colour at all (no-color.org). The order of the checks is supports-color's, which main's
 * Ink renderer used, with main's own override `HERMES_TUI_TRUECOLOR` on top.
 */

export type ColorDepth = 'none' | 'ansi16' | 'ansi256' | 'truecolor'

export type Environment = Readonly<Record<string, string | undefined>>

const truthy = (value: string): boolean => /^(?:1|true|yes|on)$/i.test(value)
const falsy = (value: string): boolean => /^(?:0|false|no|off)$/i.test(value)

function forced(value: string): ColorDepth | null {
  if (value === '') return null
  if (falsy(value)) return 'none'
  if (value === '2') return 'ansi256'
  if (value === '3') return 'truecolor'
  return 'ansi16'
}

/** Terminals known to draw 24-bit colour that do not always say so in `COLORTERM`. */
const TRUECOLOR_PROGRAMS = new Set(['iTerm.app', 'WezTerm', 'vscode', 'ghostty'])

export function colorDepth(env: Environment): ColorDepth {
  const get = (name: string): string => (env[name] ?? '').trim()
  if (get('NO_COLOR') !== '') return 'none'
  const force = forced(get('FORCE_COLOR'))
  if (force !== null) return force
  const term = get('TERM')
  if (term === 'dumb') return 'none'
  const override = get('HERMES_TUI_TRUECOLOR')
  if (truthy(override)) return 'truecolor'
  const capped = (depth: ColorDepth): ColorDepth =>
    falsy(override) && depth === 'truecolor' ? 'ansi256' : depth
  const colorterm = get('COLORTERM')
  if (colorterm === 'truecolor' || colorterm === '24bit') return capped('truecolor')
  const program = get('TERM_PROGRAM')
  if (program === 'Apple_Terminal') return 'ansi256'
  if (TRUECOLOR_PROGRAMS.has(program)) return capped('truecolor')
  if (/-direct$|truecolor|^xterm-kitty$|^xterm-ghostty$|^wezterm/.test(term)) return capped('truecolor')
  if (/256/.test(term)) return 'ansi256'
  return term === '' ? 'none' : 'ansi16'
}

interface Rgb {
  readonly r: number
  readonly g: number
  readonly b: number
}

function rgbOf(hex: string): Rgb | null {
  if (!/^#[0-9a-fA-F]{6}$/.test(hex)) return null
  const n = Number.parseInt(hex.slice(1), 16)
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 }
}

const distance = (a: Rgb, b: Rgb): number => (a.r - b.r) ** 2 + (a.g - b.g) ** 2 + (a.b - b.b) ** 2

/** A channel's step in the xterm colour cube (0, 95, 135, 175, 215, 255), and the step's value. */
const level = (v: number): number => (v < 48 ? 0 : v < 115 ? 1 : Math.floor((v - 35) / 40))
const value = (l: number): number => (l === 0 ? 0 : 55 + l * 40)

/** The xterm 256-colour index nearest to a colour: the 6x6x6 cube or the grey ramp. */
function index256(c: Rgb): number {
  const [r, g, b] = [level(c.r), level(c.g), level(c.b)]
  const cube = { r: value(r), g: value(g), b: value(b) }
  const mean = (c.r + c.g + c.b) / 3
  const step = Math.max(0, Math.min(23, Math.round((mean - 8) / 10)))
  const grey = { r: 8 + step * 10, g: 8 + step * 10, b: 8 + step * 10 }
  return distance(c, grey) < distance(c, cube) ? 232 + step : 16 + 36 * r + 6 * g + b
}

/** xterm's default 16 colours, in SGR order (30-37, then 90-97). */
const ANSI16: readonly Rgb[] = [
  [0, 0, 0],
  [205, 0, 0],
  [0, 205, 0],
  [205, 205, 0],
  [0, 0, 238],
  [205, 0, 205],
  [0, 205, 205],
  [229, 229, 229],
  [127, 127, 127],
  [255, 0, 0],
  [0, 255, 0],
  [255, 255, 0],
  [92, 92, 255],
  [255, 0, 255],
  [0, 255, 255],
  [255, 255, 255],
].map(([r = 0, g = 0, b = 0]) => ({ r, g, b }))

function index16(c: Rgb): number {
  let best = 0
  ANSI16.forEach((candidate, i) => {
    const known = ANSI16[best]
    if (known !== undefined && distance(c, candidate) < distance(c, known)) best = i
  })
  return best
}

/** SGR parameters for a colour as foreground or background at a depth (`''`: draw no colour). */
export function colorParams(hex: string, layer: 'fg' | 'bg', depth: ColorDepth): string {
  const c = rgbOf(hex)
  if (c === null) return ''
  const base = layer === 'fg' ? 38 : 48
  switch (depth) {
    case 'none':
      return ''
    case 'truecolor':
      return `${base};2;${c.r};${c.g};${c.b}`
    case 'ansi256':
      return `${base};5;${index256(c)}`
    case 'ansi16': {
      const i = index16(c)
      return `${(layer === 'fg' ? 30 : 40) + (i < 8 ? i : i - 8 + 60)}`
    }
    default: {
      const _exhaustive: never = depth
      return _exhaustive
    }
  }
}
