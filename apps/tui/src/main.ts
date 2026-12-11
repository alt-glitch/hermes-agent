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
          this.plain ? fg : rgba(st.fg, fg),
          this.plain ? bg : rgba(st.bg, bg),
          attrs,
        )
        x += textWidth(s.text)
      }
    })
  }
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
    useMouse: process.env['HERMES_TUI_DISABLE_MOUSE'] !== '1',
    debounceDelay: 1,
    synchronizedOutput: muxed ? 'never' : 'auto',
  })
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
    { theme: launch.theme === 'light' ? DAY : NIGHT, density: 'comfortable', toolLines: 3, status: 'line' },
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
}

void main()
