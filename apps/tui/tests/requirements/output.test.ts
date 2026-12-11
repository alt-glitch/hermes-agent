/**
 * Terminal requirements O01-O09 (`notes/plans/terminal.md` section 3): what the program writes.
 * Each row runs the shipped UI (`dist/hermes-terminal.js`, see `stacks.ts`) in a real terminal core,
 * its stand-in backend replying with hostile text (`backend.ts`), and reads the bytes the UI wrote
 * (under tmux, the pane's own output through `pipe-pane`, not tmux's redraw), and where the row is
 * about what a person sees, the screen too.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { closeCores } from './cores'
import { stacks, withUi, type Stack, type UiRun } from './stacks'

/** The last state of each DEC private mode the bytes set or reset (`CSI ? n h` / `CSI ? n l`). */
function decModes(bytes: string): { ever: Set<number>; last: Map<number, 'h' | 'l'> } {
  const ever = new Set<number>()
  const last = new Map<number, 'h' | 'l'>()
  for (const piece of bytes.split('\x1b[?').slice(1)) {
    const m = /^([0-9;]+)([hl])/.exec(piece)
    if (m === null) continue
    const on = m[2] === 'h' ? 'h' : 'l'
    for (const n of (m[1] ?? '').split(';').map(Number)) {
      if (on === 'h') ever.add(n)
      last.set(n, on)
    }
  }
  return { ever, last }
}

interface Colours {
  /** Any foreground or background colour other than the default (39/49). */
  readonly any: boolean
  /** A 24-bit colour (`38;2;…` / `48;2;…`). */
  readonly truecolor: boolean
  /** A 256-colour index (`38;5;n` / `48;5;n`). */
  readonly indexed: boolean
  /** Bold was set somewhere. */
  readonly bold: boolean
}

function colours(bytes: string): Colours {
  let any = false
  let truecolor = false
  let indexed = false
  let bold = false
  for (const piece of bytes.split('\x1b[').slice(1)) {
    const m = /^([0-9;:]*)m/.exec(piece)
    if (m === null) continue
    const params = (m[1] ?? '').split(/[;:]/).map(Number)
    for (let i = 0; i < params.length; i++) {
      const p = params[i] ?? 0
      if (p === 1) bold = true
      if (p === 38 || p === 48) {
        any = true
        if (params[i + 1] === 2) truecolor = true
        if (params[i + 1] === 5) indexed = true
        i += params[i + 1] === 2 ? 4 : 2
      } else if (
        (p >= 30 && p <= 37) ||
        (p >= 40 && p <= 47) ||
        (p >= 90 && p <= 97) ||
        (p >= 100 && p <= 107)
      )
        any = true
    }
  }
  return { any, truecolor, indexed, bold }
}

/** Where an escape sequence starting at `i` (an ESC) ends, exclusive. */
function escapeEnd(bytes: string, i: number): number {
  const kind = bytes[i + 1] ?? ''
  if (kind === '[') {
    let j = i + 2
    while (j < bytes.length && !/[@-~]/.test(bytes[j] ?? '')) j++
    return j + 1
  }
  if (kind === ']' || kind === 'P' || kind === '_' || kind === '^' || kind === 'X') {
    for (let j = i + 2; j < bytes.length; j++) {
      if (bytes[j] === '\x07') return j + 1
      if (bytes[j] === '\x1b' && bytes[j + 1] === '\\') return j + 2
    }
    return bytes.length
  }
  return i + 2
}

/**
 * The text a person would see in colour: printable characters drawn while a foreground colour is
 * set, and any cell drawn on a background colour. (A colour set on blank cells shows nothing: the
 * renderer clears cells white-on-default before the UI draws.)
 */
function colouredText(bytes: string): string {
  let fg = false
  let bg = false
  let seen = ''
  for (let i = 0; i < bytes.length;) {
    const c = bytes[i] ?? ''
    if (c === '\x1b') {
      const end = escapeEnd(bytes, i)
      const unit = bytes.slice(i, end)
      const body = unit.slice(2, -1)
      if (unit.startsWith('\x1b[') && unit.endsWith('m') && /^[0-9;:]*$/.test(body)) {
        const params = body.split(/[;:]/).map(p => (p === '' ? 0 : Number(p)))
        for (let k = 0; k < params.length; k++) {
          const p = params[k] ?? 0
          if (p === 0) fg = bg = false
          else if (p === 39) fg = false
          else if (p === 49) bg = false
          else if (p === 38 || p === 48) {
            if (p === 38) fg = true
            else bg = true
            k += params[k + 1] === 2 ? 4 : 2
          } else if ((p >= 30 && p <= 37) || (p >= 90 && p <= 97)) fg = true
          else if ((p >= 40 && p <= 47) || (p >= 100 && p <= 107)) bg = true
        }
      }
      i = end
      continue
    }
    if (c >= ' ' && ((fg && c !== ' ') || bg)) seen += c
    i++
  }
  return seen
}

/**
 * Modes put back as the terminal had them rather than turned off: 25 (the cursor, shown at the
 * end) and 2027 (grapheme clusters), which OpenTUI asks the terminal about (DECRQM) before it sets
 * it, and at exit sets again where the terminal had it set (WezTerm, Ghostty, tmux 3.4).
 */
const RESTORED_AS_FOUND = new Set([25, 2027])

/** Every mode the UI turned on is off at the end; the cursor is shown; the normal screen is back. */
function expectRestored(bytes: string): void {
  const { ever, last } = decModes(bytes)
  const turnedOn = [...ever].filter(n => !RESTORED_AS_FOUND.has(n))
  expect(turnedOn.length).toBeGreaterThan(0)
  for (const n of turnedOn) expect({ mode: n, last: last.get(n) }).toEqual({ mode: n, last: 'l' })
  expect(last.get(25)).toBe('h')
  expect(last.get(1049) ?? 'l').toBe('l')
}

const SIGNALS = [
  ['SIGTERM', 143],
  ['SIGHUP', 129],
] as const

/** Ctrl+C clears the draft, a second one quits. */
async function quit(ui: UiRun): Promise<string> {
  await ui.type('abc', '\x03', '\x03')
  expect(await ui.exited()).toEqual({ code: 0, signal: null })
  return ui.output()
}

function row(id: string, what: string, body: () => Promise<void>): void {
  test(`${id} ${what}`, body, 40_000)
}

afterAll(closeCores)

describe.each(stacks())('output in $name', (stack: Stack) => {
  row('O01', 'every mode turned on is turned off at exit, mouse included (1e5ff4a577, d05497f812)', () =>
    withUi(stack, {}, async ui => {
      const bytes = await quit(ui)
      const { ever } = decModes(bytes)
      // mouse and paste at least (focus reports, 1004, OpenTUI leaves off under Zellij)
      for (const mode of [1000, 1002, 1006, 2004]) expect(ever.has(mode)).toBe(true)
      expectRestored(bytes)
    }),
  )

  row('O02', 'no DEC 2026 synchronized output under Zellij (d509e6df2f, 5d8569d043)', () =>
    // Under a Zellij stack the UI is really inside Zellij; elsewhere it is told so as Zellij would.
    withUi(stack, stack.mux === 'zellij' ? {} : { ZELLIJ: '0', ZELLIJ_SESSION_NAME: 'req' }, async ui => {
      await ui.type('abc', '\x1b[200~x\ny\x1b[201~')
      expect(await ui.output()).not.toContain('\x1b[?2026h')
    }),
  )

  row('O03', 'no DEC 2026 under tmux', () =>
    // Under a tmux stack the UI is really inside tmux; alone, it is told so as tmux would.
    withUi(
      stack,
      stack.mux === 'tmux' ? {} : { TMUX: '/tmp/tmux-1/default,1,0', TERM: 'tmux-256color' },
      async ui => {
        await ui.type('abc')
        expect(await ui.output()).not.toContain('\x1b[?2026h')
      },
    ),
  )

  row(
    'O04',
    "no 24-bit colour where unsupported: Terminal.app's SGR 38;2 reads as dim (2725d3225b, 4cc6da84a1)",
    async () => {
      await withUi(stack, { TERM_PROGRAM: 'Apple_Terminal', TERM: 'xterm-256color' }, async ui => {
        await ui.type('abc')
        // Behind a multiplexer the UI talks to the multiplexer (tmux sets its own TERM_PROGRAM),
        // which converts colour for the terminal outside: what that terminal receives is the row,
        // read where the core records it.
        const bytes = stack.mux === null ? await ui.output() : await ui.terminalOutput()
        // WezTerm and kitty name themselves to XTVERSION, and OpenTUI takes 24-bit colour from that
        // name over TERM_PROGRAM: no Apple Terminal answers so, and these cores cannot play one.
        if (bytes === null || stack.core === 'wezterm' || stack.core === 'kitty') return
        const seen = colours(bytes)
        expect(seen.truecolor).toBe(false)
        expect(seen.indexed).toBe(true)
      })
      // And 24-bit where the terminal says it has it, so the row is not passed by never using it.
      await withUi(stack, { COLORTERM: 'truecolor' }, async ui => {
        await ui.type('abc')
        expect(colours(await ui.output()).truecolor).toBe(true)
      })
    },
  )

  row(
    'O05',
    'a raw OSC 8 in untrusted text cannot become a link or hide later text (e4919bc141, 91b539d666)',
    () =>
      withUi(stack, {}, async ui => {
        const screen = (await ui.screen()).join('\n')
        expect(screen).toContain('docs.python.org AFTER-LINK')
        expect(screen).toContain('AFTER-OPEN')
        expect(await ui.output()).not.toContain('\x1b]8;')
      }),
  )

  row('O06', 'raw CSI/OSC in untrusted text never reaches the terminal', () =>
    withUi(stack, {}, async ui => {
      const screen = (await ui.screen()).join('\n')
      expect(screen).toContain('-INJECTED')
      expect(screen).toContain('AFTER-CSI')
      const bytes = await ui.output()
      expect(bytes).not.toContain('PWNED')
      // a C1 CSI is one code point (U+009B, two bytes in UTF-8); a lone 0x9b byte is inside other characters
      expect(Buffer.from(bytes, 'latin1').toString('utf8')).not.toContain('\u009b')
      expect(bytes).not.toContain('\x1b[3J-INJECTED')
    }),
  )

  row('O07', 'cursor shown and normal screen back at exit', () =>
    withUi(stack, {}, async ui => {
      const { last } = decModes(await quit(ui))
      expect(last.get(25)).toBe('h')
      expect(last.get(1049)).toBe('l')
    }),
  )

  row('O08', '`NO_COLOR` writes no colour', () =>
    withUi(stack, { NO_COLOR: '1', COLORTERM: 'truecolor' }, async ui => {
      await ui.type('abc')
      const bytes = await ui.output()
      expect(colouredText(bytes)).toBe('')
      expect(colours(bytes).bold).toBe(true) // NO_COLOR is about colour; emphasis stays
    }).then(
      // and the same UI without it does draw in colour, so the row is not passed by never using it
      () =>
        withUi(stack, { COLORTERM: 'truecolor' }, async ui => {
          await ui.type('abc')
          expect(colouredText(await ui.output())).not.toBe('')
        }),
    ),
  )

  row('O09', 'SIGTERM/SIGHUP restore the terminal and exit 128+n', async () => {
    for (const [signal, code] of SIGNALS) {
      await withUi(stack, {}, async ui => {
        await ui.type('abc')
        ui.signal(signal)
        expect(await ui.exited()).toEqual({ code, signal: null })
        expectRestored(await ui.output())
      })
    }
  })
})
