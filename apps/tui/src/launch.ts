/**
 * Everything the process is told at start, read once into a frozen value: the environment the
 * launcher (`hermes --tui`) sets and the few arguments the UI takes itself. Nothing else in the
 * UI reads `process.env` or `process.argv`.
 */

import { join } from 'node:path'
import type { NewSession } from '@hermes/wire'

export interface Launch {
  readonly home: string
  readonly cwd: string
  /** Per-session policy shared by both interactive UIs and line mode. */
  readonly creation: NewSession
  /** The command that starts the backend on stdio. */
  readonly backend: readonly string[]
  /** `hermes` for a command run in this terminal (`/setup`): the launcher's own executable (`HERMES_BIN`, as main). */
  readonly hermesBin: string
  /** A session to open, or `latest` for the newest one (`--continue`). */
  readonly resume: string | null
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
  /** `/heapdump`'s folder (`HERMES_HEAPDUMP_DIR`, else `<home>/heapdumps`) and its cap (`HERMES_HEAPDUMP_MAX_BYTES`). */
  readonly heapdumps: { readonly dir: string; readonly maxBytes: number }
  /** What `/theme-info` reports about how light or dark was decided: the variables a terminal sets. */
  readonly themeEnv: readonly (readonly [string, string | null])[]
  /** What the conversation starts with (`hermes -q TEXT --image PATH` on a terminal), sent once it is ready. */
  readonly seed: Seed | null
  /** `hermes -v` / `-Q`: tool calls drawn in full or not at all, instead of folded. */
  readonly toolProgress: 'verbose' | 'off' | null
}

/** The launcher's `-q`/`--query-file` text (sent literally, never as a command) and its images. */
export interface Seed {
  readonly text: string
  readonly images: readonly string[]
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
  'HERMES_MODEL',
  'HERMES_INFERENCE_MODEL',
  'HERMES_TUI_PROVIDER',
  'HERMES_TUI_OWNER_PID',
  'HERMES_TUI_RESUME_ARGV',
  'HERMES_TUI_RESUME_SESSION_ONLY',
  'HERMES_TUI_MAX_TURNS',
  'HERMES_TUI_TOOLSETS',
  'HERMES_TUI_SKILLS',
  'HERMES_TUI_CHECKPOINTS',
  'HERMES_TUI_PASS_SESSION_ID',
  'HERMES_TUI_ACCEPT_HOOKS',
  'HERMES_TUI_IGNORE_RULES',
  'HERMES_TUI_YOLO',
  'HERMES_TUI_IGNORE_USER_CONFIG',
  'HERMES_TUI_QUERY',
  'HERMES_TUI_IMAGES',
  'HERMES_TUI_TOOL_PROGRESS',
  'HERMES_TUI_REASONING',
  'HERMES_TUI_BASE_URL',
  'HERMES_TUI_API_KEY',
  'HERMES_TUI_SOURCE',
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

const names = (value: string) =>
  value
    .split(/[,\n]/)
    .map(name => name.trim())
    .filter(Boolean)

function creationOptions(env: NodeJS.ProcessEnv): NewSession {
  const model = env['HERMES_MODEL']?.trim() || env['HERMES_INFERENCE_MODEL']?.trim() || ''
  const provider = env['HERMES_TUI_PROVIDER']?.trim() ?? ''
  const turns = env['HERMES_TUI_MAX_TURNS']?.trim()
  const max = turns === undefined || turns === '' ? undefined : Number(turns)
  if (max !== undefined && !Number.isSafeInteger(max)) {
    throw new LaunchError('HERMES_TUI_MAX_TURNS must be an integer')
  }
  const skills = [...new Set(names(env['HERMES_TUI_SKILLS'] ?? ''))]
  const toolsets = env['HERMES_TUI_TOOLSETS']
  const text = (name: string) => env[name]?.trim() ?? ''
  return Object.freeze({
    ...(text('HERMES_TUI_SOURCE') ? { source: text('HERMES_TUI_SOURCE') } : {}),
    ...(model || provider ? { model: { model, provider } } : {}),
    ...(text('HERMES_TUI_REASONING') ? { reasoning: text('HERMES_TUI_REASONING') } : {}),
    ...(text('HERMES_TUI_BASE_URL') ? { base_url: text('HERMES_TUI_BASE_URL') } : {}),
    ...(text('HERMES_TUI_API_KEY') ? { api_key: text('HERMES_TUI_API_KEY') } : {}),
    ...(truthy(env['HERMES_TUI_IGNORE_USER_CONFIG']) ? { ignore_user_config: true } : {}),
    ...(max === undefined ? {} : { max_turns: max }),
    ...(toolsets === undefined ? {} : { toolsets: names(toolsets) }),
    ...(skills.length ? { skills } : {}),
    ...(truthy(env['HERMES_TUI_CHECKPOINTS']) ? { checkpoints: true } : {}),
    ...(truthy(env['HERMES_TUI_PASS_SESSION_ID']) ? { pass_session_id: true } : {}),
    ...(truthy(env['HERMES_TUI_ACCEPT_HOOKS']) || truthy(env['HERMES_ACCEPT_HOOKS'])
      ? { accept_hooks: true }
      : {}),
    ...(truthy(env['HERMES_TUI_IGNORE_RULES']) || truthy(env['HERMES_IGNORE_RULES'])
      ? { ignore_rules: true }
      : {}),
    ...(truthy(env['HERMES_TUI_YOLO']) || truthy(env['HERMES_YOLO_MODE']) ? { yolo: true } : {}),
  })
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
    creation: creationOptions(env),
    cwd: env['HERMES_CWD'] ?? cwd,
    backend: parseBackend(env['HERMES_TUI_BACKEND'], env['HERMES_PYTHON'] ?? 'python3'),
    hermesBin: env['HERMES_BIN']?.trim() || 'hermes',
    resume: parseResume(argv, env),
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
    heapdumps: {
      dir: env['HERMES_HEAPDUMP_DIR']?.trim() || join(home, 'heapdumps'),
      maxBytes:
        Number(env['HERMES_HEAPDUMP_MAX_BYTES']) > 0
          ? Number(env['HERMES_HEAPDUMP_MAX_BYTES'])
          : 2 * 1024 ** 3,
    },
    themeEnv: ['HERMES_TUI_BACKGROUND', 'HERMES_TUI_THEME', 'COLORFGBG', 'TERM_PROGRAM'].map(
      name => [name, env[name] ?? null] as const,
    ),
    seed: parseSeed(env),
    toolProgress: parseToolProgress(env['HERMES_TUI_TOOL_PROGRESS']),
  })
}

function parseSeed(env: NodeJS.ProcessEnv): Seed | null {
  const text = env['HERMES_TUI_QUERY'] ?? ''
  let images: unknown = []
  try {
    images = JSON.parse(env['HERMES_TUI_IMAGES'] ?? '[]')
  } catch {
    throw new LaunchError('HERMES_TUI_IMAGES is not a JSON list of strings')
  }
  if (!isStringList(images)) throw new LaunchError('HERMES_TUI_IMAGES is not a JSON list of strings')
  if (text.trim() === '' && images.length === 0) return null
  // main's Ink TUI: an image alone asks what it shows.
  return Object.freeze({ text: text.trim() === '' ? 'What do you see in this image?' : text, images })
}

function parseToolProgress(raw: string | undefined): 'verbose' | 'off' | null {
  const value = (raw ?? '').trim().toLowerCase()
  if (value === '') return null
  if (value === 'verbose' || value === 'off') return value
  throw new LaunchError(`invalid HERMES_TUI_TOOL_PROGRESS: ${raw}`)
}

/** The environment the backend child gets: ours, with the home pinned. */
export function backendEnv(env: NodeJS.ProcessEnv, launch: Launch): NodeJS.ProcessEnv {
  const out: NodeJS.ProcessEnv = { ...env, HERMES_HOME: launch.home }
  for (const name of UI_ONLY) delete out[name]
  return out
}
