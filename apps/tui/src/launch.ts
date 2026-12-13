/**
 * Everything the process is told at start, read once into a frozen value: the environment the
 * launcher (`hermes --tui`) sets and the few arguments the UI takes itself. Nothing else in the
 * UI reads `process.env` or `process.argv`.
 */

import { join } from 'node:path'
import { decode, parseJson, ShapeError, type NewSession } from '@hermes/wire'

export interface Launch {
  readonly home: string
  readonly cwd: string
  /** The command that starts the backend on stdio. */
  readonly backend: readonly string[]
  /** A session to open, or `latest` for the newest one (`--continue`). */
  readonly resume: string | null
  /**
   * How a new conversation starts (`HERMES_TUI_SESSION`): the launch flags `-m`, `--provider`,
   * `--reasoning`, `-t`, `-s`, `--yolo`, ... as the launcher hands them over; empty when none.
   */
  readonly create: NewSession
  readonly activeSessionFile: string | null
  readonly theme: 'light' | 'dark' | null
  readonly userHome: string
  readonly version: string
  /** OSC strings end in ST on kitty, BEL elsewhere (main's `osc()`). */
  readonly kitty: boolean
  /** Embedded in the web dashboard (`HERMES_TUI_DASHBOARD`): no resume record for the pane. */
  readonly dashboard: boolean
  /** What the launcher handed over for OSC 7577 (program resume), or null when it reports nothing. */
  readonly resumeReport: ResumeReport | null
  /** Native mode (`HERMES_TUI_NATIVE`, the launcher's `display.tui_native`): inline, no intro, no mouse. */
  readonly native: boolean
  /** Draw in the normal screen, not the alternate one (native, `HERMES_TUI_INLINE`, Termux). */
  readonly inline: boolean
  /** Inside tmux, whose passthrough an OSC 52 copy needs. */
  readonly tmux: boolean
  /** `HERMES_TUI_NO_CONFIRM`: `/new` and `/clear` do not ask first. */
  readonly noConfirm: boolean
}

/** The launcher's OSC 7577 facts: the pane's token, its own pid, and the argv that brings this home back. */
export interface ResumeReport {
  readonly token: string
  readonly ownerPid: number
  readonly prefix: readonly string[]
  /** A launch with bypass flags has no bare form: report only with a session to resume. */
  readonly sessionOnly: boolean
}

/** Variables meant for the UI alone; the backend child never sees them. */
const UI_ONLY = [
  'OSC7577_TOKEN',
  'HERMES_TUI_SESSION',
  'HERMES_TUI_OWNER_PID',
  'HERMES_TUI_RESUME_ARGV',
  'HERMES_TUI_RESUME_SESSION_ONLY',
]

const isStringList = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item: unknown) => typeof item === 'string')

function parseResumeReport(env: NodeJS.ProcessEnv): ResumeReport | null {
  const token = env['OSC7577_TOKEN'] ?? ''
  const pid = (env['HERMES_TUI_OWNER_PID'] ?? '').trim()
  if (!/^[A-Za-z0-9_-]{22,64}$/.test(token) || !/^[1-9][0-9]*$/.test(pid)) return null
  let prefix: unknown
  try {
    prefix = JSON.parse(env['HERMES_TUI_RESUME_ARGV'] ?? '')
  } catch {
    return null
  }
  if (!isStringList(prefix) || prefix.length === 0 || prefix.includes('')) return null
  return { token, ownerPid: Number(pid), prefix, sessionOnly: env['HERMES_TUI_RESUME_SESSION_ONLY'] === '1' }
}

const truthy = (value: string | undefined): boolean => /^(?:1|true|yes|on)$/i.test((value ?? '').trim())
const falsy = (value: string | undefined): boolean => /^(?:0|false|no|off)$/i.test((value ?? '').trim())
const toggle = (value: string | undefined): boolean | null =>
  truthy(value) ? true : falsy(value) ? false : null

/** Termux turns its own defaults on (inline) unless `HERMES_TUI_TERMUX_MODE` says otherwise. */
function termux(env: NodeJS.ProcessEnv): boolean {
  const inTermux =
    (env['TERMUX_VERSION'] ?? '') !== '' || (env['PREFIX'] ?? '').includes('/data/data/com.termux/files/usr')
  return inTermux && (toggle(env['HERMES_TUI_TERMUX_MODE']) ?? true)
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
  if (!isStringList(parsed) || parsed.length === 0) {
    throw new LaunchError('HERMES_TUI_BACKEND is not a JSON list of strings')
  }
  return parsed
}

function parseCreate(raw: string | undefined): NewSession {
  if (raw === undefined || raw === '') return {}
  const parsed = parseJson(raw)
  if (parsed === undefined) throw new LaunchError('HERMES_TUI_SESSION is not JSON')
  try {
    return decode('NewSession', parsed)
  } catch (error) {
    if (error instanceof ShapeError) throw new LaunchError(`HERMES_TUI_SESSION is not a NewSession: ${error.message}`)
    throw error
  }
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
    create: parseCreate(env['HERMES_TUI_SESSION']),
    activeSessionFile: env['HERMES_TUI_ACTIVE_SESSION_FILE'] ?? null,
    theme: theme === 'light' || theme === 'dark' ? theme : null,
    userHome,
    version,
    kitty: env['TERM'] === 'xterm-kitty' || (env['KITTY_WINDOW_ID'] ?? '') !== '',
    dashboard: truthy(env['HERMES_TUI_DASHBOARD']),
    resumeReport: parseResumeReport(env),
    native: truthy(env['HERMES_TUI_NATIVE']),
    inline: truthy(env['HERMES_TUI_NATIVE']) || (toggle(env['HERMES_TUI_INLINE']) ?? termux(env)),
    tmux: (env['TMUX'] ?? '') !== '',
    noConfirm: truthy(env['HERMES_TUI_NO_CONFIRM']),
  })
}

/** The environment the backend child gets: ours, with the home pinned. */
export function backendEnv(env: NodeJS.ProcessEnv, launch: Launch): NodeJS.ProcessEnv {
  const out: NodeJS.ProcessEnv = { ...env, HERMES_HOME: launch.home }
  for (const name of UI_ONLY) delete out[name]
  return out
}
