/**
 * Terminal requirements O01-O09 (`notes/plans/terminal.md` section 3): what the program writes.
 * Each row runs the probe (`probe.ts`) in a real terminal core and reads the bytes the probe wrote
 * (under tmux, the pane's own output through `pipe-pane`, not tmux's redraw), and where the row is
 * about what a person sees, the screen too.
 */

import { afterAll, describe, expect, test } from 'bun:test'
import { closeCores } from './cores'
import { stacks, withProbe, type ProbeRun, type Stack } from './stacks'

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

/** Every mode the probe turned on is off at the end; the cursor is shown; the normal screen is back. */
function expectRestored(bytes: string): void {
  const { ever, last } = decModes(bytes)
  expect([...ever].filter(n => n !== 25).length).toBeGreaterThan(0)
  for (const n of ever) if (n !== 25) expect({ mode: n, last: last.get(n) }).toEqual({ mode: n, last: 'l' })
  expect(last.get(25)).toBe('h')
  expect(last.get(1049) ?? 'l').toBe('l')
}

/** Rows this tree's layer fails at this commit; each is fixed (and moved out of here) in `term/`. */
const TODO = new Set<string>([])

const SIGNALS = [
  ['SIGTERM', 143],
  ['SIGHUP', 129],
] as const

async function quit(probe: ProbeRun): Promise<string> {
  await probe.type('abc', '\x11')
  expect(await probe.exited()).toEqual({ code: 0, signal: null })
  return probe.output()
}

function row(id: string, what: string, body: () => Promise<void>): void {
  if (TODO.has(id)) test.todo(`${id} ${what}`)
  else test(`${id} ${what}`, body, 15_000)
}

afterAll(closeCores)

describe.each(stacks())('output in $name', (stack: Stack) => {
  row('O01', 'every mode turned on is turned off at exit, mouse included (1e5ff4a577, d05497f812)', () =>
    withProbe(stack, {}, async probe => {
      const bytes = await quit(probe)
      const { ever } = decModes(bytes)
      for (const mode of [1000, 1002, 1006, 2004, 1004]) expect(ever.has(mode)).toBe(true)
      expectRestored(bytes)
    }),
  )

  row('O02', 'no DEC 2026 synchronized output under Zellij (d509e6df2f, 5d8569d043)', () =>
    // Under a Zellij stack the probe is really inside Zellij; elsewhere it is told so as Zellij would.
    withProbe(
      stack,
      stack.mux === 'zellij' ? {} : { ZELLIJ: '0', ZELLIJ_SESSION_NAME: 'req' },
      async probe => {
        await probe.type('abc', '\x1b[200~x\ny\x1b[201~')
        expect(await probe.output()).not.toContain('\x1b[?2026h')
      },
    ),
  )

  row('O03', 'no DEC 2026 under tmux', () =>
    // Under a tmux stack the probe is really inside tmux; alone, it is told so as tmux would.
    withProbe(
      stack,
      stack.mux === 'tmux' ? {} : { TMUX: '/tmp/tmux-1/default,1,0', TERM: 'tmux-256color' },
      async probe => {
        await probe.type('abc')
        expect(await probe.output()).not.toContain('\x1b[?2026h')
      },
    ),
  )

  row(
    'O04',
    "no 24-bit colour where unsupported: Terminal.app's SGR 38;2 reads as dim (2725d3225b, 4cc6da84a1)",
    async () => {
      await withProbe(stack, { TERM_PROGRAM: 'Apple_Terminal', TERM: 'xterm-256color' }, async probe => {
        await probe.type('abc')
        const seen = colours(await probe.output())
        expect(seen.truecolor).toBe(false)
        expect(seen.indexed).toBe(true)
      })
      // And 24-bit where the terminal says it has it, so the row is not passed by never using it.
      await withProbe(stack, { COLORTERM: 'truecolor' }, async probe => {
        await probe.type('abc')
        expect(colours(await probe.output()).truecolor).toBe(true)
      })
    },
  )

  row(
    'O05',
    'a raw OSC 8 in untrusted text cannot become a link or hide later text (e4919bc141, 91b539d666)',
    () =>
      withProbe(stack, {}, async probe => {
        const screen = (await probe.screen()).join('\n')
        expect(screen).toContain('docs.python.org AFTER-LINK')
        expect(screen).toContain('AFTER-OPEN')
        expect(await probe.output()).not.toContain('\x1b]8;')
      }),
  )

  row('O06', 'raw CSI/OSC in untrusted text never reaches the terminal', () =>
    withProbe(stack, {}, async probe => {
      const screen = await probe.screen()
      expect(screen[0]).toContain('REQ-PROBE READY')
      expect(screen.join('\n')).toContain('-INJECTED')
      expect(screen.join('\n')).toContain('AFTER-CSI')
      const bytes = await probe.output()
      expect(bytes).not.toContain('PWNED')
      expect(bytes).not.toContain('\x9b')
      expect(bytes).not.toContain('\x1b[3J-INJECTED')
    }),
  )

  row('O07', 'cursor shown and normal screen back at exit', () =>
    withProbe(stack, {}, async probe => {
      const { last } = decModes(await quit(probe))
      expect(last.get(25)).toBe('h')
      expect(last.get(1049)).toBe('l')
    }),
  )

  row('O08', '`NO_COLOR` writes no colour', () =>
    withProbe(stack, { NO_COLOR: '1', COLORTERM: 'truecolor' }, async probe => {
      await probe.type('abc')
      const seen = colours(await probe.output())
      expect(seen.any).toBe(false)
      expect(seen.bold).toBe(true) // NO_COLOR is about colour; emphasis stays
    }),
  )

  row('O09', 'SIGTERM/SIGHUP restore the terminal and exit 128+n', async () => {
    for (const [signal, code] of SIGNALS) {
      await withProbe(stack, {}, async probe => {
        await probe.type('abc')
        probe.signal(signal)
        expect(await probe.exited()).toEqual({ code, signal: null })
        expectRestored(await probe.output())
      })
    }
  })
})
