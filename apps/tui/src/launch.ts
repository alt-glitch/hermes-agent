/**
 * Everything the process is told at start, read once into a frozen value: the environment the
 * launcher (`hermes --tui`) sets and the few arguments the UI takes itself. Nothing else in the
 * UI reads `process.env` or `process.argv`.
 */

import { join } from 'node:path'

export interface Launch {
  readonly home: string
  readonly cwd: string
  /** The command that starts the backend on stdio. */
  readonly backend: readonly string[]
  /** A session to open, or `latest` for the newest one (`--continue`). */
  readonly resume: string | null
  readonly activeSessionFile: string | null
  readonly theme: 'light' | 'dark' | null
  readonly userHome: string
  readonly version: string
}

export class LaunchError extends Error {}

function parseBackend(raw: string | undefined, python: string): string[] {
  if (raw === undefined || raw === '') return [python, '-m', 'hermes.rpc', '--stdio']
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new LaunchError('HERMES_TUI_BACKEND is not a JSON list of strings')
  }
  if (!Array.isArray(parsed) || parsed.length === 0 || !parsed.every(p => typeof p === 'string')) {
    throw new LaunchError('HERMES_TUI_BACKEND is not a JSON list of strings')
  }
  return parsed
}

function parseResume(argv: readonly string[], env: NodeJS.ProcessEnv): string | null {
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i]
    if (arg === '--resume' || arg === '-r') return argv[i + 1] ?? 'latest'
    if (arg?.startsWith('--resume=')) return arg.slice('--resume='.length)
    if (arg === '--continue' || arg === '-c') return 'latest'
  }
  const fromEnv = env['HERMES_TUI_RESUME']
  return fromEnv === undefined || fromEnv === '' ? null : fromEnv
}

export function parseLaunch(
  env: NodeJS.ProcessEnv,
  argv: readonly string[],
  cwd: string,
  version: string,
): Launch {
  const userHome = env['HOME'] ?? ''
  const home = env['HERMES_HOME'] ?? join(userHome, '.hermes')
  const theme = env['HERMES_TUI_THEME']
  return Object.freeze({
    home,
    cwd: env['HERMES_CWD'] ?? cwd,
    backend: parseBackend(env['HERMES_TUI_BACKEND'], env['HERMES_PYTHON'] ?? 'python3'),
    resume: parseResume(argv, env),
    activeSessionFile: env['HERMES_TUI_ACTIVE_SESSION_FILE'] ?? null,
    theme: theme === 'light' || theme === 'dark' ? theme : null,
    userHome,
    version,
  })
}

/** The environment the backend child gets: ours, with the home pinned. */
export function backendEnv(env: NodeJS.ProcessEnv, launch: Launch): NodeJS.ProcessEnv {
  return { ...env, HERMES_HOME: launch.home }
}
