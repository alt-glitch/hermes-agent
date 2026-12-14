/**
 * `hermes --tui`: the terminal UI's process. Reads its launch facts once, paints the first frame
 * at once, starts the backend beside it, and leaves the terminal as it found it on every exit path.
 */

import { App } from './app/app'
import { legacyCells } from './app/cells'
import { backendEnv, LaunchError, parseLaunch } from './launch'
import { measureWith } from './text/width'
import { Terminal } from './term/terminal'
import { Backend } from './wire/backend'

declare const HERMES_TUI_BUILD: string | undefined
const VERSION = typeof HERMES_TUI_BUILD === 'string' ? HERMES_TUI_BUILD : '0.0.0'

function main(): void {
  if (!process.stdin.isTTY) {
    process.stdout.write('hermes-tui: no TTY\n')
    process.exitCode = 0
    return
  }
  let launch
  try {
    launch = parseLaunch(process.env, process.argv.slice(2), process.cwd(), VERSION)
  } catch (error) {
    if (!(error instanceof LaunchError)) throw error
    process.stderr.write(`hermes-tui: ${error.message}\n`)
    process.exitCode = 2
    return
  }
  const terminal = new Terminal(
    { stdin: process.stdin, stdout: process.stdout },
    { inline: launch.inline, clearOnExit: launch.native },
  )
  let app: App | null = null
  const backend = new Backend(
    {
      argv: launch.backend,
      env: backendEnv(process.env, launch),
      cwd: launch.cwd,
      home: launch.home,
      version: VERSION,
    },
    connection => app?.connectionChanged(connection),
  )
  const exit = (code: number): void => {
    terminal.leave()
    process.exit(code)
  }
  app = new App(launch, terminal, backend, exit)
  for (const [signal, code] of [
    ['SIGTERM', 143],
    ['SIGHUP', 129],
    ['SIGINT', 130],
  ] as const) {
    process.on(signal, () => {
      // An interrupt from the keyboard is the user ending Hermes; a hang-up or kill is not.
      if (app === null) exit(code)
      else app.stop(code, signal === 'SIGINT')
    })
  }
  // The backend's start (~150 ms of Python) overlaps the first paint.
  backend.start()
  app.start()
}

// The old bundle draws with its own writer under Node without FFI: it keeps its own table (app/cells.ts).
measureWith(legacyCells)
main()
