/**
 * Bare `hermes`: the terminal UI. Paints at once on OpenTUI, starts the backend beside it, and the
 * composer takes keys from the first frame. Without a terminal (a pipe, CI, `TERM=dumb`) it runs the
 * line fallback instead and never draws a frame.
 */

import { spawnSync } from 'node:child_process'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createCliRenderer, NativeSession, type KeyEvent } from '@opentui/core'
import { backendEnv, LaunchError, parseLaunch } from './launch'
import { runLines } from './lines/run'
import { measureWith, useWidthMethod } from './text/width'
import { rendererMeasure } from './ui/measure'
import { TerminalApp } from './run/app'
import { DAY, NIGHT } from './views/palette'
import type { Screen } from './views/screen'
import { mount, type Over } from './ui/root'
import { Surface } from './ui/surface'
import { Backend, type Connection } from './wire/backend'

declare const HERMES_TUI_BUILD: string | undefined
const VERSION = typeof HERMES_TUI_BUILD === 'string' ? HERMES_TUI_BUILD : '0.0.0'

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
  // Text is measured as OpenTUI draws it, the line fallback's too.
  measureWith(rendererMeasure)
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
  // Our own handle on the renderer's output queue: the title and resume records go out between frames, in order.
  const output = new NativeSession(process.stdout)
  const encoder = new TextEncoder()
  const renderer = await createCliRenderer({
    nativeSession: output,
    exitOnCtrlC: false,
    // Inline: a footer at the bottom of the normal screen; settled messages go to the terminal's scrollback above.
    screenMode: launch.inline ? 'split-footer' : 'alternate-screen',
    footerHeight: 2,
    useMouse: !launch.native && process.env['HERMES_TUI_DISABLE_MOUSE'] !== '1',
    debounceDelay: 1,
    synchronizedOutput: muxed ? 'never' : 'auto',
  })
  unstickInput(process.stdin)
  // Lay text out as this renderer measures it; the terminal's answer to the capability queries can change it.
  useWidthMethod(renderer.widthMethod)
  const plain = (process.env['NO_COLOR'] ?? '') !== ''
  const ui = await mount(renderer, plain)
  const surface = ui.surface
  const exit = (code: number): void => {
    // A quit or Ctrl+C ends the session for the pane, so its resume record goes too; a signal from outside keeps it.
    app?.reports.close(code === 0 || code === 130)
    backend.leaving()
    const left = app?.stop() ?? Promise.resolve()
    // Inline, the conversation is in the scrollback already.
    const last = code === 0 && !launch.inline ? (app?.epilogue() ?? '') : ''
    renderer.destroy()
    // The terminal is restored only once `closed` settles (OpenTUI's contract); then, on the normal
    // screen, the last exchange stays in the scrollback after a quit.
    void (async () => {
      // The server ends the conversation it is told this UI left (main's REPL stamps) and is stopped as soon as it
      // has, not after the terminal is restored (a terminal that went away never says it is).
      const second = new Promise(done => setTimeout(done, 1000))
      const stopped = Promise.race([left, second])
        .catch(() => null)
        .then(() => backend.stop())
      await Promise.all([Promise.race([renderer.closed, second]).catch(() => null), stopped])
      if (last !== '') process.stdout.write(`\n${last}`)
      // Native mode leaves a clean screen, as main's clearNativeTuiFrame (the scrollback keeps the conversation).
      if (launch.native) process.stdout.write('\x1b[2J\x1b[H')
      process.exit(code)
    })()
  }
  const draw = (s: Screen, over: Over): void => {
    if (launch.inline && renderer.footerHeight !== s.rows.length)
      renderer.footerHeight = Math.max(1, s.rows.length)
    surface.rows = s.rows
    ui.over(over)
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
      write: bytes => void output.write(encoder.encode(bytes)),
      status: record => void renderer.setProgramStatus(record),
      notify: m => void renderer.triggerNotification(m, 'Hermes'),
      copy: t => renderer.copyToClipboardOSC52(t),
      scrollback: rows =>
        renderer.writeToScrollback(ctx => {
          const printed = new Surface(ctx.renderContext, { width: ctx.width, height: rows.length })
          printed.rows = rows
          printed.plain = plain
          return {
            root: printed,
            width: ctx.width,
            height: rows.length,
            startOnNewLine: true,
            trailingNewline: true,
          }
        }),
      suspend: () => {
        if (process.platform === 'win32') return
        void (async () => {
          await renderer.suspend()
          process.once('SIGCONT', () => {
            void (async () => {
              await renderer.resume()
              app?.reports.again()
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
      hermes: async args => {
        await renderer.suspend()
        // The same install that started this UI (the launcher's HERMES_BIN), as main's externalCli.
        const run = spawnSync(launch.hermesBin, [...args], { stdio: 'inherit' })
        await renderer.resume()
        return run.error === undefined ? { code: run.status } : { code: null, error: run.error.message }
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
      // a Cmd chord types nothing (kitty reports Cmd+Z as `z` with the super bit)
      text: e.super !== true && (e.sequence.length === 1 || !e.sequence.startsWith('\x1b')) ? e.sequence : '',
      ctrl: e.ctrl,
      alt: e.meta || e.option,
      shift: e.shift,
      super: e.super === true,
    }),
  )
  renderer.keyInput.on('paste', (e: { bytes: Uint8Array }) => app?.paste(new TextDecoder().decode(e.bytes)))
  renderer.on('resize', () => app?.render())
  renderer.on('capabilities', () => {
    if (useWidthMethod(renderer.widthMethod)) app?.render()
  })
  // A drag over the transcript selects its text; Ctrl+C or a right click copies it (run/select.ts).
  surface.onMouseDown = e => app?.pointer('down', e.x, e.y, e.button)
  surface.onMouseDrag = e => app?.pointer('drag', e.x, e.y)
  surface.onMouseUp = e => app?.pointer('up', e.x, e.y)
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
