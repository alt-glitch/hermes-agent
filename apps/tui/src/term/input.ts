/**
 * Terminal input: bytes in, events out.
 *
 * A pure state machine over code points. It never looks at how the bytes were chunked: feeding a
 * stream in any number of pieces yields the same events as feeding it whole (the UTF-8 decoder
 * holds a split character, every escape sequence state survives the end of a chunk). What a
 * terminal leaves ambiguous is settled only by `idle()`, which the caller invokes when no byte has
 * arrived for a while (`pending` says how long):
 * - a lone Esc is the Esc key;
 * - a sequence cut off mid-way (a report split by a slow read or a stalled loop) survives the first
 *   idle, so its rest still joins it, and is dropped, never typed, at the second with no byte
 *   between (main's f354323547);
 * - a bracketed paste whose end marker never comes is delivered as it stands and input goes back
 *   to keys (main's afb20a1d67).
 *
 * Understood: UTF-8 text, C0 controls, CSI and SS3 keys with xterm modifiers, kitty keyboard
 * (`CSI u`), xterm modifyOtherKeys (`CSI 27;m;c~`), bracketed paste, SGR mouse, focus reports,
 * and the replies to queries (device attributes, cursor position, OSC colours, kitty flags).
 */

export type KeyName =
  | 'char'
  | 'enter'
  | 'tab'
  | 'backspace'
  | 'delete'
  | 'insert'
  | 'escape'
  | 'up'
  | 'down'
  | 'left'
  | 'right'
  | 'home'
  | 'end'
  | 'pageup'
  | 'pagedown'
  | `f${number}`

export interface Key {
  readonly kind: 'key'
  readonly name: KeyName
  /** The character typed, for `char` (one code point, so never half a surrogate pair). */
  readonly text: string
  readonly ctrl: boolean
  readonly alt: boolean
  readonly shift: boolean
  readonly meta: boolean
}

export interface Paste {
  readonly kind: 'paste'
  /** Line endings normalized to `\n`. */
  readonly text: string
}

export type MouseAction = 'press' | 'release' | 'drag' | 'move' | 'wheel-up' | 'wheel-down'

export interface Mouse {
  readonly kind: 'mouse'
  readonly action: MouseAction
  readonly button: number
  /** Zero-based cell coordinates. */
  readonly x: number
  readonly y: number
  readonly ctrl: boolean
  readonly alt: boolean
  readonly shift: boolean
}

export interface Focus {
  readonly kind: 'focus'
  readonly focused: boolean
}

/** A terminal's answer to a query the program sent. */
export interface Reply {
  readonly kind: 'reply'
  readonly what: 'attributes' | 'cursor' | 'osc' | 'kitty-flags' | 'dcs'
  readonly body: string
}

export type InputEvent = Key | Paste | Mouse | Focus | Reply

/** What `idle()` would settle: a lone Esc, a sequence cut off mid-way, or a paste with no end yet. */
export type Pending = 'escape' | 'sequence' | 'paste'

const ESC = '\x1b'
const PASTE_END = `${ESC}[201~`

type State =
  | { readonly s: 'ground' }
  | { readonly s: 'esc' }
  | { readonly s: 'csi'; readonly body: string }
  | { readonly s: 'ss3' }
  | { readonly s: 'string'; readonly intro: ']' | 'P' | '_'; readonly body: string; readonly sawEsc: boolean }
  | { readonly s: 'mouse-x10'; readonly bytes: string }
  | { readonly s: 'paste'; readonly body: string }

const GROUND: State = { s: 'ground' }

export function key(
  name: KeyName,
  with_: Partial<Pick<Key, 'ctrl' | 'alt' | 'shift' | 'meta' | 'text'>> = {},
): Key {
  return {
    kind: 'key',
    name,
    text: with_.text ?? '',
    ctrl: with_.ctrl ?? false,
    alt: with_.alt ?? false,
    shift: with_.shift ?? false,
    meta: with_.meta ?? false,
  }
}

export class InputParser {
  private state: State = GROUND
  private readonly decoder = new TextDecoder('utf-8')
  /** An idle has passed since the last byte with a sequence open: the next idle drops it. */
  private stale = false

  /** Parse a chunk of bytes; events completed by it are returned in order. */
  feed(bytes: Uint8Array): InputEvent[] {
    return this.feedText(this.decoder.decode(bytes, { stream: true }))
  }

  /** Parse already-decoded text (code points; a trailing high surrogate waits for its pair). */
  feedText(text: string): InputEvent[] {
    const out: InputEvent[] = []
    if (text !== '') this.stale = false
    for (const char of this.carry(text)) this.step(char, out)
    return out
  }

  /** No input for a while: settle what is pending (see the module comment). */
  idle(): InputEvent[] {
    const state = this.state
    switch (state.s) {
      case 'ground':
        return []
      case 'esc':
        this.state = GROUND
        return [key('escape')]
      case 'paste':
        this.state = GROUND
        return state.body === '' ? [] : [pasteOf(state.body)]
      case 'csi':
      case 'ss3':
      case 'string':
      case 'mouse-x10':
        if (!this.stale) {
          this.stale = true
          return []
        }
        this.stale = false
        this.state = GROUND
        // `Esc [` and `Esc O` with nothing after them were Alt+[ and Alt+O; anything longer was a
        // sequence cut off, and its pieces are not keys.
        if (state.s === 'csi' && state.body === '') return [key('char', { text: '[', alt: true })]
        if (state.s === 'ss3') return [key('char', { text: 'O', alt: true })]
        return []
      default: {
        const _exhaustive: never = state
        return _exhaustive
      }
    }
  }

  /** Whether `idle()` would change anything, and how long the caller should wait before it. */
  get pending(): Pending | null {
    switch (this.state.s) {
      case 'ground':
        return null
      case 'esc':
        return 'escape'
      case 'paste':
        return 'paste'
      case 'csi':
      case 'ss3':
      case 'string':
      case 'mouse-x10':
        return 'sequence'
      default: {
        const _exhaustive: never = this.state
        return _exhaustive
      }
    }
  }

  private high = '';

  /** Code points of `text`, holding back a trailing high surrogate until its low half comes. */
  private *carry(text: string): Generator<string> {
    let input = this.high + text
    this.high = ''
    const last = input.charCodeAt(input.length - 1)
    if (last >= 0xd800 && last <= 0xdbff) {
      this.high = input.slice(-1)
      input = input.slice(0, -1)
    }
    yield* input
  }

  private step(char: string, out: InputEvent[]): void {
    const state = this.state
    switch (state.s) {
      case 'ground':
        if (char === ESC) this.state = { s: 'esc' }
        else out.push(plain(char, false))
        return
      case 'esc':
        this.afterEsc(char, out)
        return
      case 'csi':
        this.inCsi(state.body, char, out)
        return
      case 'ss3':
        this.state = GROUND
        out.push(ss3(char))
        return
      case 'string':
        this.inString(state, char, out)
        return
      case 'mouse-x10': {
        const bytes = state.bytes + char
        if (bytes.length < 3) {
          this.state = { s: 'mouse-x10', bytes }
          return
        }
        this.state = GROUND
        out.push(x10Mouse(bytes))
        return
      }
      case 'paste': {
        const body = state.body + char
        if (body.endsWith(PASTE_END)) {
          this.state = GROUND
          out.push(pasteOf(body.slice(0, -PASTE_END.length)))
        } else {
          this.state = { s: 'paste', body }
        }
      }
    }
  }

  private afterEsc(char: string, out: InputEvent[]): void {
    this.state = GROUND
    if (char === '[') this.state = { s: 'csi', body: '' }
    else if (char === 'O') this.state = { s: 'ss3' }
    else if (char === ']' || char === 'P' || char === '_')
      this.state = { s: 'string', intro: char, body: '', sawEsc: false }
    else if (char === ESC) {
      out.push(key('escape'))
      this.state = { s: 'esc' }
    } else out.push(plain(char, true))
  }

  private inCsi(body: string, char: string, out: InputEvent[]): void {
    const code = char.charCodeAt(0)
    if (code >= 0x20 && code <= 0x3f) {
      this.state = { s: 'csi', body: body + char }
      return
    }
    this.state = GROUND
    if (code < 0x40 || code > 0x7e) {
      // Not a CSI after all (a control or a non-ASCII character): what came so far was Alt+[.
      out.push(key('char', { text: '[', alt: true }))
      for (const c of body) this.step(c, out)
      this.step(char, out)
      return
    }
    if (char === 'M' && body === '') {
      this.state = { s: 'mouse-x10', bytes: '' }
      return
    }
    if (char === '~' && body === '200') {
      this.state = { s: 'paste', body: '' }
      return
    }
    const event = csi(body, char)
    if (event !== null) out.push(event)
  }

  private inString(state: Extract<State, { s: 'string' }>, char: string, out: InputEvent[]): void {
    const ends = char === '\x07' || (state.sawEsc && char === '\\')
    if (ends) {
      this.state = GROUND
      const what = state.intro === ']' ? 'osc' : 'dcs'
      if (state.intro !== '_') out.push({ kind: 'reply', what, body: state.body })
      return
    }
    if (state.sawEsc) {
      // An Esc that does not end the string: keep both.
      this.state = { ...state, body: `${state.body}${ESC}${char === ESC ? '' : char}`, sawEsc: char === ESC }
      return
    }
    this.state = char === ESC ? { ...state, sawEsc: true } : { ...state, body: state.body + char }
  }
}

function pasteOf(body: string): Paste {
  return { kind: 'paste', text: body.replace(/\r\n?/g, '\n') }
}

/** A character outside any sequence. */
function plain(char: string, alt: boolean): Key {
  const code = char.charCodeAt(0)
  if (char === '\r') return key('enter', { alt })
  if (char === '\t') return key('tab', { alt })
  if (char === '\x7f' || char === '\x08') return key('backspace', { alt, ctrl: char === '\x08' })
  if (code === 0) return key('char', { ctrl: true, alt, text: ' ' })
  if (code < 0x20) return key('char', { ctrl: true, alt, text: String.fromCharCode(code + 0x60) })
  return key('char', { alt, text: char })
}

function ss3(char: string): Key {
  const named = ARROWS[char]
  if (named !== undefined) return key(named)
  const fn = 'PQRS'.indexOf(char)
  if (fn >= 0) return key(`f${fn + 1}`)
  return key('char', { text: char, alt: true })
}

const ARROWS: Readonly<Record<string, KeyName>> = {
  A: 'up',
  B: 'down',
  C: 'right',
  D: 'left',
  H: 'home',
  F: 'end',
}

const TILDE: Readonly<Record<string, KeyName>> = {
  '1': 'home',
  '2': 'insert',
  '3': 'delete',
  '4': 'end',
  '5': 'pageup',
  '6': 'pagedown',
  '7': 'home',
  '8': 'end',
  '11': 'f1',
  '12': 'f2',
  '13': 'f3',
  '14': 'f4',
  '15': 'f5',
  '17': 'f6',
  '18': 'f7',
  '19': 'f8',
  '20': 'f9',
  '21': 'f10',
  '23': 'f11',
  '24': 'f12',
}

/** xterm's modifier parameter: 1 + (shift 1, alt 2, ctrl 4, meta 8). */
function mods(param: string | undefined): Pick<Key, 'ctrl' | 'alt' | 'shift' | 'meta'> {
  const bits = Math.max(0, (Number.parseInt(param ?? '1', 10) || 1) - 1)
  return { shift: (bits & 1) !== 0, alt: (bits & 2) !== 0, ctrl: (bits & 4) !== 0, meta: (bits & 8) !== 0 }
}

function csi(body: string, final: string): InputEvent | null {
  if (body.startsWith('<') && (final === 'M' || final === 'm')) return sgrMouse(body.slice(1), final === 'm')
  if (body.startsWith('?') && final === 'c') return { kind: 'reply', what: 'attributes', body: body.slice(1) }
  if (body.startsWith('?') && final === 'u')
    return { kind: 'reply', what: 'kitty-flags', body: body.slice(1) }
  if (final === 'I' && body === '') return { kind: 'focus', focused: true }
  if (final === 'O' && body === '') return { kind: 'focus', focused: false }
  const params = body.split(';')
  if (final === 'R' && params.length === 2 && !(params[0] === '1' && body.length <= 4)) {
    return { kind: 'reply', what: 'cursor', body }
  }
  const named = ARROWS[final]
  if (named !== undefined) return key(named, mods(params[1]))
  if (final === 'Z') return key('tab', { shift: true })
  if (final === 'P' || final === 'Q' || final === 'R' || final === 'S')
    return key(`f${'PQRS'.indexOf(final) + 1}`, mods(params[1]))
  if (final === 'u') return kitty(params)
  if (final === '~') {
    if (params[0] === '27' && params.length >= 3) return codepointKey(Number(params[2]), mods(params[1]))
    const name = TILDE[params[0] ?? '']
    return name === undefined ? null : key(name, mods(params[1]))
  }
  return null
}

/**
 * `CSI code[:shifted[:base]];mods[:event][;text] u`: the kitty keyboard protocol. The code is the
 * unshifted key; the shifted one comes only when the program asked for alternates.
 */
function kitty(params: readonly string[]): Key | null {
  const [unshifted, shifted] = (params[0] ?? '').split(':').map(n => Number.parseInt(n, 10))
  const [modifier, event] = (params[1] ?? '1').split(':')
  if (event === '3') return null // key release
  if (unshifted === undefined || !Number.isFinite(unshifted)) return null
  const m = mods(modifier)
  const code = m.shift && shifted !== undefined && Number.isFinite(shifted) ? shifted : unshifted
  return codepointKey(code, m)
}

/**
 * A key reported by code point (kitty, modifyOtherKeys). Shift without Ctrl is typing: the text is
 * the shifted character, as a legacy terminal would have sent it (`R` for Shift+r; main's
 * c3ce41645c). With Ctrl the key stays a chord on the unshifted name (`ctrl+shift+z`).
 */
function codepointKey(code: number, m: Pick<Key, 'ctrl' | 'alt' | 'shift' | 'meta'>): Key | null {
  if (!Number.isFinite(code) || code < 0 || code > 0x10ffff) return null
  if (code === 13) return key('enter', m)
  if (code === 9) return key('tab', m)
  if (code === 27) return key('escape', m)
  if (code === 127 || code === 8) return key('backspace', m)
  if (code >= 57344 && code <= 63743) return null // kitty's private-use function keys: not bound here
  const text = String.fromCodePoint(code)
  const upper = text.toUpperCase()
  // A capital that is more than one character (ß -> SS) is not one key's text: keep the key's own.
  const shifted = m.shift && !m.ctrl && [...upper].length === 1 ? upper : text
  return key('char', { ...m, text: shifted })
}

function sgrMouse(body: string, release: boolean): Mouse | null {
  const [b, x, y] = body.split(';').map(n => Number.parseInt(n, 10))
  if (b === undefined || x === undefined || y === undefined || [b, x, y].some(Number.isNaN)) return null
  return mouseOf(b, x - 1, y - 1, release)
}

function x10Mouse(bytes: string): Mouse {
  const [b, x, y] = [...bytes].map(c => c.charCodeAt(0) - 32)
  return mouseOf(b ?? 0, (x ?? 1) - 1, (y ?? 1) - 1, (b ?? 0) % 4 === 3)
}

function mouseOf(code: number, x: number, y: number, release: boolean): Mouse {
  const base = {
    kind: 'mouse' as const,
    x,
    y,
    shift: (code & 4) !== 0,
    alt: (code & 8) !== 0,
    ctrl: (code & 16) !== 0,
  }
  const button = code & 3
  if ((code & 64) !== 0) return { ...base, action: button === 0 ? 'wheel-up' : 'wheel-down', button: 0 }
  if ((code & 32) !== 0) return { ...base, action: button === 3 ? 'move' : 'drag', button }
  return { ...base, action: release ? 'release' : 'press', button }
}
