/**
 * The programs the judge drives. `main`: `hermes --tui` from the frozen baseline, with its TUI built
 * from a copy (COMMON.md, "Running main's TypeScript apps"). `new`: this tree's terminal UI
 * (`hermes-terminal.js`, OpenTUI under Node with FFI) on this tree's backend, as bare `hermes` starts
 * it. `old`: the earlier bundle (`hermes-tui.js`), until the tests still driving it move to `new`
 * and it is deleted.
 */

import { join } from 'node:path'
import type { Launch } from './terminal'
import { REPO, type World } from './world'

export type TargetName = 'main' | 'new' | 'old'

/** The terminal UI's bundle, as `hermes` starts it. */
export const TERMINAL_BUNDLE = join(REPO, 'apps', 'tui', 'dist', 'hermes-terminal.js')

const MAIN_WRAPPER = process.env['HERMES_MAIN_WRAPPER'] ?? '/home/dev/workspaces/_refs/b.sh'
const MAIN_HERMES =
  process.env['HERMES_MAIN_HERMES'] ??
  '/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/hermes'
const MAIN_TUI_DIR =
  process.env['HERMES_TUI_MAIN_DIR'] ?? '/home/dev/workspaces/_refs/tmp/tui/main-copy/ui-tui'

function baseEnv(world: World): Record<string, string> {
  return {
    PATH: process.env['PATH'] ?? '/usr/bin:/bin',
    HOME: join(world.root, 'user'),
    TERM: 'xterm-256color',
    COLORTERM: 'truecolor',
    LANG: 'C.UTF-8',
    LC_ALL: 'C.UTF-8',
    TZ: 'UTC',
  }
}

export function launchFor(
  target: TargetName,
  world: World,
  args: readonly string[],
  size: readonly [number, number],
  extraEnv: Readonly<Record<string, string>> = {},
): Launch {
  const [cols, rows] = size
  if (target === 'main') {
    return {
      argv: [MAIN_WRAPPER, MAIN_HERMES, '--tui', ...args],
      env: { ...baseEnv(world), BENCH_HOME: world.home, BENCH_CWD: world.work, HERMES_TUI_DIR: MAIN_TUI_DIR },
      cwd: world.work,
      cols,
      rows,
    }
  }
  const command =
    target === 'old'
      ? ['node', join(REPO, 'apps', 'tui', 'dist', 'hermes-tui.js')]
      : (process.env['HERMES_TUI_NEW']?.split(' ') ?? [
          'node',
          '--experimental-ffi',
          '--no-warnings',
          TERMINAL_BUNDLE,
        ])
  return {
    argv: [...command, ...args],
    env: {
      ...baseEnv(world),
      HERMES_HOME: world.home,
      HERMES_PYTHON: join(REPO, '.venv', 'bin', 'python'),
      HERMES_CWD: world.work,
      // A stand-in backend for a check (e.g. one serving a registry not merged yet), as JSON argv.
      ...(process.env['HERMES_TUI_BACKEND'] === undefined
        ? {}
        : { HERMES_TUI_BACKEND: process.env['HERMES_TUI_BACKEND'] }),
      ...extraEnv,
    },
    cwd: world.work,
    cols,
    rows,
  }
}
