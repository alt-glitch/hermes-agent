/**
 * Which shell the embedded terminal runs, and the environment it gets.
 *
 * `HERMES_DESKTOP_SHELL` (a path or a name on PATH) wins everywhere; `SHELL` is honoured on
 * macOS and Linux (on Windows it is usually a stray MSYS path the console cannot start). Without
 * either: zsh, bash, sh on POSIX; PowerShell 7, Windows PowerShell, then `COMSPEC` on Windows.
 */

import { accessSync, constants } from 'node:fs'
import { basename, delimiter, isAbsolute, join } from 'node:path'

export interface ShellSpec {
  readonly file: string
  readonly args: readonly string[]
  readonly name: string
}

const executable = (path: string): boolean => {
  if (!isAbsolute(path)) return false
  try {
    accessSync(path, constants.X_OK)
    return true
  } catch {
    return false
  }
}

export function onPath(name: string, env: NodeJS.ProcessEnv, windows: boolean): string | null {
  const exts = windows ? ['', ...(env['PATHEXT'] ?? '.EXE;.CMD;.BAT').split(';')] : ['']
  for (const dir of (env['PATH'] ?? '').split(windows ? ';' : delimiter)) {
    for (const ext of exts) {
      const candidate = join(dir, name + ext)
      if (dir !== '' && executable(candidate)) return candidate
    }
  }
  return null
}

/** How each shell family starts interactive: login shells for zsh and bash, no logo for PowerShell. */
export function shellSpec(file: string): ShellSpec {
  const name = basename(file)
  const lower = name.toLowerCase()
  if (lower.startsWith('pwsh') || lower.startsWith('powershell')) return { file, args: ['-NoLogo'], name }
  if (lower.startsWith('cmd')) return { file, args: [], name }
  return { file, args: lower.includes('zsh') || lower.includes('bash') ? ['-il'] : ['-i'], name }
}

export function resolveShell(env: NodeJS.ProcessEnv, platform: NodeJS.Platform): ShellSpec {
  const windows = platform === 'win32'
  // An empty setting is no setting (main reads them with `||`).
  const override = (env['HERMES_DESKTOP_SHELL'] || (windows ? '' : env['SHELL']) || '').trim()
  if (override !== '') {
    const found = executable(override) ? override : onPath(override, env, windows)
    if (found !== null) return shellSpec(found)
  }
  if (windows) {
    const root = env['SystemRoot'] ?? env['windir'] ?? 'C:\\Windows'
    const builtin = join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    return shellSpec(
      onPath('pwsh', env, true) ?? (executable(builtin) ? builtin : null) ?? env['COMSPEC'] ?? 'cmd.exe',
    )
  }
  return shellSpec(['/bin/zsh', '/bin/bash', '/bin/sh'].find(executable) ?? '/bin/sh')
}

/**
 * Git Bash (MSYS) rewrites a slash-led native flag such as `tasklist /FI` into a path. On Windows a
 * shell gets both opt-outs unless the user set them (main 0f6554792f, #101826; the Python terminal
 * tool sets the same defaults).
 */
export function msysGuards(env: NodeJS.ProcessEnv, windows: boolean): void {
  if (!windows) return
  if (!Object.hasOwn(env, 'MSYS_NO_PATHCONV')) env['MSYS_NO_PATHCONV'] = '1'
  if (!Object.hasOwn(env, 'MSYS2_ARG_CONV_EXCL')) env['MSYS2_ARG_CONV_EXCL'] = '*'
}

/**
 * The shell's environment: the app's, minus what a package manager or a non-terminal launcher
 * leaked into it (npm settings, NO_COLOR, TERM=dumb), plus what a real xterm-compatible terminal
 * sets. `HERMES_DESKTOP_TERMINAL` tells a `hermes` started in it that it runs inside the app.
 */
export function terminalEnv(
  base: NodeJS.ProcessEnv,
  platform: NodeJS.Platform,
  version: string,
): Record<string, string> {
  const env: Record<string, string> = {}
  for (const [key, value] of Object.entries(base)) {
    if (value === undefined) continue
    // A device shell opened while viewing a remote gateway is still local. Neither
    // the gateway bearer nor the instruction to dial it belongs to nested programs.
    if (key === 'HERMES_DESKTOP_REMOTE_URL' || key === 'HERMES_DESKTOP_REMOTE_TOKEN') continue
    if (/^(npm_config_|npm_package_|pnpm_config_)/.test(key)) continue
    if (key === 'NO_COLOR' || key === 'FORCE_COLOR' || key === 'COLORFGBG') continue
    env[key] = value
  }
  // glibc refuses the bare "UTF-8" macOS accepts; reuse the user's LANG there, else C.UTF-8. An
  // empty variable is unset here, as in main's terminalLcCtype.
  env['LC_CTYPE'] = base['LC_CTYPE'] || (platform === 'darwin' ? 'UTF-8' : base['LANG'] || 'C.UTF-8')
  env['TERM'] = 'xterm-256color'
  env['COLORTERM'] = 'truecolor'
  env['TERM_PROGRAM'] = 'Hermes'
  env['TERM_PROGRAM_VERSION'] = version
  env['HERMES_DESKTOP_TERMINAL'] = '1'
  msysGuards(env, platform === 'win32')
  return env
}
