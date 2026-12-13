/**
 * Bare `hermes`: the terminal UI. Paints at once on OpenTUI, starts the backend beside it, and the
 * composer takes keys from the first frame. Without a terminal (a pipe, CI, `TERM=dumb`) it runs the
 * line fallback instead and never draws a frame.
 */

import { spawnSync } from 'node:child_process'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  createCliRenderer,
  Renderable,
  RGBA,
  TextAttributes,
  type KeyEvent,
  type OptimizedBuffer,
} from '@opentui/core'
import { backendEnv, LaunchError, parseLaunch } from './launch'
import { runLines } from './lines/run'
import { TerminalApp } from './run/app'
import type { Line } from './text/styled'
import { textWidth } from './text/width'
import { DAY, NIGHT } from './views/palette'
import type { Screen } from './views/screen'
import { Backend, type Connection } from './wire/backend'

declare const HERMES_TUI_BUILD: string | undefined
const VERSION = typeof HERMES_TUI_BUILD === 'string' ? HERMES_TUI_BUILD : '0.0.0'

const colours = new Map<string, RGBA>()
function rgba(hex: string | null | undefined, fallback: RGBA): RGBA {
  if (hex === null || hex === undefined) return fallback
  let c = colours.get(hex)
  if (c === undefined) {
    c = RGBA.fromHex(hex)
    colours.set(hex, c)
  }
  return c
}

/** `NO_COLOR`: the terminal's own colours (SGR 39/49), never a colour of ours (O08). */
const PLAIN_FG = RGBA.defaultForeground()
const PLAIN_BG = RGBA.defaultBackground()

/** One drawing surface: the screen's rows written into OpenTUI's buffer; no renderable per message. */
class Surface extends Renderable {
  rows: readonly Line[] = []
  plain = false
  protected override renderSelf(buffer: OptimizedBuffer): void {
    const fg = RGBA.fromInts(215, 215, 215, 255)
    const bg = RGBA.fromInts(0, 0, 0, 0)
    this.rows.forEach((row, y) => {
      let x = 0
      for (const s of row) {
        const st = s.style
        const attrs =
          (st.bold === true ? TextAttributes.BOLD : 0) |
          (st.dim === true ? TextAttributes.DIM : 0) |
          (st.italic === true ? TextAttributes.ITALIC : 0) |
          (st.underline === true ? TextAttributes.UNDERLINE : 0) |
          (st.inverse === true ? TextAttributes.INVERSE : 0)
        buffer.drawText(
          s.text,
          x,
          y,
          this.plain ? PLAIN_FG : rgba(st.fg, fg),
          this.plain ? PLAIN_BG : rgba(st.bg, bg),
          attrs,
        )
        x += textWidth(s.text)
      }
    })
  }
}

const PASTE_START = '\x1b[200~'
const PASTE_END = '\x1b[201~'
const MOUSE_START = '\x1b[<'

/** Whether `text` ends in a mouse report cut off (`CSI <` and its numbers, no final). */
function endsInCutMouse(text: string): boolean {
  const at = text.lastIndexOf(MOUSE_START)
  return at >= 0 && /^[0-9;]*$/.test(text.slice(at + MOUSE_START.length))
}
/** How long input may stay silent in an open paste or a cut mouse report before it is unstuck. */
const STUCK_MS = 500

/**
 * Input the renderer's parser would hold forever, unstuck. This listens beside the renderer on
 * stdin; when input has been silent for `STUCK_MS`:
 * - K04: inside a bracketed paste whose end marker never came (a dropped byte, a killed `cat`),
 *   which would swallow every key after it, Enter and Ctrl+C included: it hands the renderer the
 *   end marker, so the paste lands in the draft and the next key is a key again;
 * - K10: after a mouse report cut short, which OpenTUI 0.9.9 waits on without a deadline and, where
 *   the Kitty keyboard protocol is on (Ghostty, kitty), completes with the next key typed, losing
 *   it: it hands the renderer a NUL, which ends the report (a fragment, never typed) and is itself
 *   a Ctrl+@ the app ignores.
 * A report split across reads by less than `STUCK_MS` still arrives whole.
 */
function unstickInput(stdin: NodeJS.ReadStream): void {
  let pasting = false
  let tail = ''
  let timer: ReturnType<typeof setTimeout> | null = null
  stdin.on('data', (chunk: Buffer | string) => {
    const text = tail + (typeof chunk === 'string' ? chunk : chunk.toString('latin1'))
    const start = text.lastIndexOf(PASTE_START)
    const end = text.lastIndexOf(PASTE_END)
    if (start !== end) pasting = start > end
    const unstick = pasting ? PASTE_END : endsInCutMouse(text) ? '\x00' : null
    tail = text.slice(-32)
    if (timer !== null) clearTimeout(timer)
    timer = null
    if (unstick !== null)
      timer = setTimeout(() => {
        timer = null
        stdin.emit('data', Buffer.from(unstick, 'latin1'))
      }, STUCK_MS)
  })
}

async function main(): Promise<void> {
  let launch
  try {
    launch = parseLaunch(process.env, process.argv.slice(2), process.cwd(), VERSION)
  } catch (error) {
    if (!(error instanceof LaunchError)) throw error
    process.stderr.write(`hermes: ${error.message}\n`)
    process.exitCode = 2
    return
  }
  let app: TerminalApp | null = null
  const listeners: ((c: Connection) => void)[] = []
  const backend = new Backend(
    {
      argv: launch.backend,
      env: backendEnv(process.env, launch),
      cwd: launch.cwd,
      home: launch.home,
      version: VERSION,
    },
    connection => {
      app?.connectionChanged(connection)
      for (const l of listeners) l(connection)
    },
  )
  if (!process.stdin.isTTY || !process.stdout.isTTY || process.env['TERM'] === 'dumb') {
    process.exitCode = await runLines(launch, backend, l => listeners.push(l))
    return
  }
  backend.start()
  const muxed = (process.env['TMUX'] ?? '') !== '' || (process.env['ZELLIJ'] ?? '') !== ''
  const renderer = await createCliRenderer({
    exitOnCtrlC: false,
    screenMode: launch.inline ? 'main-screen' : 'alternate-screen',
    useMouse: !launch.native && process.env['HERMES_TUI_DISABLE_MOUSE'] !== '1',
    debounceDelay: 1,
    synchronizedOutput: muxed ? 'never' : 'auto',
  })
  unstickInput(process.stdin)
  const surface = new Surface(renderer.root.ctx, { width: '100%', height: '100%' })
  surface.plain = (process.env['NO_COLOR'] ?? '') !== ''
  renderer.root.add(surface)
  const exit = (code: number): void => {
    app?.stop()
    backend.stop()
    const last = code === 0 ? (app?.epilogue() ?? '') : ''
    renderer.destroy()
    // The terminal is restored only once `closed` settles (OpenTUI's contract); then, on the normal
    // screen, the last exchange stays in the scrollback after a quit.
    void (async () => {
      await Promise.race([renderer.closed, new Promise(done => setTimeout(done, 1000))]).catch(() => null)
      if (last !== '') process.stdout.write(`\n${last}`)
      process.exit(code)
    })()
  }
  const draw = (s: Screen): void => {
    surface.rows = s.rows
    if (s.cursor === null) renderer.setCursorPosition(0, 0, false)
    else renderer.setCursorPosition(s.cursor.col + 1, s.cursor.row + 1, true)
    surface.requestRender()
  }
  app = new TerminalApp(
    launch,
    backend,
    {
      theme: launch.theme === 'light' ? DAY : NIGHT,
      density: 'comfortable',
      // `hermes -v` shows tool results in full, `-Q` hides them (main's HERMES_TUI_TOOL_PROGRESS).
      toolLines: launch.toolProgress === 'verbose' ? 100_000 : launch.toolProgress === 'off' ? 0 : 3,
      status: 'line',
    },
    () => ({ cols: renderer.width, rows: renderer.height }),
    draw,
    exit,
    {
      title: t => renderer.setTerminalTitle(t),
      notify: m => void renderer.triggerNotification(m, 'Hermes'),
      copy: t => renderer.copyToClipboardOSC52(t),
      suspend: () => {
        if (process.platform === 'win32') return
        void (async () => {
          await renderer.suspend()
          process.once('SIGCONT', () => {
            void (async () => {
              await renderer.resume()
              app?.render()
            })()
          })
          // The whole job: under `hermes` the launcher waits on this process, and a shell sees a job stop
          // only when all of it has stopped.
          process.kill(0, 'SIGTSTP')
        })()
      },
      mouse: on => {
        if (on !== undefined) renderer.useMouse = on
        return renderer.useMouse
      },
      edit: async text => {
        const file = join(tmpdir(), `hermes-draft-${process.pid}.md`)
        writeFileSync(file, text, { mode: 0o600 })
        await renderer.suspend()
        const editor = process.env['VISUAL'] ?? process.env['EDITOR'] ?? 'vi'
        // `sh -c` so an editor with arguments (`code -w`) works; the file is an argument, never spliced in.
        const run = spawnSync('sh', ['-c', `${editor} "$1"`, 'sh', file], { stdio: 'inherit' })
        await renderer.resume()
        try {
          return run.status === 0 ? readFileSync(file, 'utf8') : null
        } finally {
          rmSync(file, { force: true })
        }
      },
    },
  )
  renderer.keyInput.on('keypress', (e: KeyEvent) =>
    app?.key({
      name: e.name,
      text: e.sequence.length === 1 || !e.sequence.startsWith('\x1b') ? e.sequence : '',
      ctrl: e.ctrl,
      alt: e.meta || e.option,
      shift: e.shift,
    }),
  )
  renderer.keyInput.on('paste', (e: { bytes: Uint8Array }) => app?.paste(new TextDecoder().decode(e.bytes)))
  renderer.on('resize', () => app?.render())
  surface.onMouseScroll = e => {
    const d = e.scroll?.direction
    if (d === 'up' || d === 'down') app?.wheel(d)
  }
  for (const [signal, code] of [
    ['SIGTERM', 143],
    ['SIGHUP', 129],
    ['SIGINT', 130],
  ] as const)
    process.on(signal, () => exit(code))
  app.start()
  // A backend that said hello while the renderer was being made changed state before the app
  // existed: hand the app the state it missed.
  if (backend.connection.s !== 'starting') app.connectionChanged(backend.connection)
}

void main()
