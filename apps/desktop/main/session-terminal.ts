/** Give a local conversation to the user's terminal. Like an update handoff this starts an
 * independent process, which keeps running after Desktop quits. Only main chooses executables. */
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdir, stat, unlink, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { canonical } from './workspace/paths.ts'
import { onPath } from './workspace/shell.ts'

export interface TerminalSession {
  readonly sessionId: string
  readonly profile: string
  readonly cwd: string | null
}

export interface TerminalRuntime {
  readonly command: string | null
  readonly platform: NodeJS.Platform
  readonly env: NodeJS.ProcessEnv
  readonly home: string
  readonly hermesHome: string
  readonly userData: string
}

const batchArgument = (value: string) => {
  if (/["\p{Cc}]/u.test(value)) throw new Error('This value cannot be passed to a Windows terminal.')
  return '"' + value.replaceAll('%', '%%') + '"'
}

const shellArgument = (value: string) => {
  if (value.includes('\0')) throw new Error('A terminal path contains a NUL byte.')
  return "'" + value.replaceAll("'", "'\\''") + "'"
}

// Terminal apps don't all inherit the opener's environment or interpret their arguments alike.
// Give them a single, private, self-removing file. Never persist the desktop's environment.
export const resumeScript = (
  windows: boolean,
  command: string,
  root: string,
  session: TerminalSession,
): string => {
  const { cwd, profile, sessionId } = session
  if (!sessionId || /[\s\p{Cc}]/u.test(sessionId) || /\p{Cc}/u.test(profile))
    throw new Error('Invalid session or profile.')
  const args = [
    command,
    '--profile',
    profile,
    '--tui',
    ...(sessionId.startsWith('-') ? ['--resume=' + sessionId] : ['--resume', sessionId]),
  ]
  const quote = windows ? batchArgument : shellArgument
  if (windows) {
    return [
      '@echo off',
      'setlocal DisableDelayedExpansion',
      'chcp 65001 >nul',
      'set ' + quote('HERMES_HOME=' + root),
      ...(cwd ? ['cd /d ' + quote(cwd) + ' || exit /b 1'] : []),
      // cmd reads a block before executing it. Remove the file even for a .cmd launcher.
      '(',
      'del "%~f0"',
      args.map(quote).join(' '),
      ')',
      '',
    ].join('\r\n')
  }
  return [
    '#!/bin/sh',
    '/bin/rm -f -- "$0"',
    'export HERMES_HOME=' + quote(root),
    ...(cwd ? ['cd ' + quote(cwd) + ' || exit 1'] : []),
    'exec ' + args.map(quote).join(' '),
    '',
  ].join('\n')
}

const emulators: readonly [string, string][] = [
  ['x-terminal-emulator', '-e'],
  ['gnome-terminal', '--'],
  ['konsole', '-e'],
  ['xfce4-terminal', '-x'],
  ['tilix', '-e'],
  ['kitty', ''],
  ['alacritty', '-e'],
  ['wezterm', '-e'],
  ['foot', ''],
  ['xterm', '-e'],
]

/** On Windows, start the emulator in the private directory so only a generated ASCII filename
 * is ever parsed by cmd.exe. On macOS Launch Services chooses the user's .command handler. */
export const terminalLaunch = (
  platform: NodeJS.Platform,
  file: string,
  dir: string,
  find: (name: string) => string | null,
): { command: string; args: string[] } => {
  if (platform === 'darwin') return { command: '/usr/bin/open', args: [join(dir, file)] }
  if (platform === 'win32') {
    const wt = find('wt.exe')
    const cmd = find('cmd.exe') ?? 'cmd.exe'
    return wt
      ? { command: wt, args: ['-d', '.', cmd, '/d', '/k', file] }
      : { command: cmd, args: ['/d', '/c', 'start', '', 'cmd.exe', '/d', '/k', file] }
  }
  for (const [emulator, flag] of emulators) {
    const command = find(emulator)
    if (command) return { command, args: [...(flag ? [flag] : []), '/bin/sh', join(dir, file)] }
  }
  throw new Error('No terminal emulator found.')
}

export async function resumeInTerminal(runtime: TerminalRuntime, session: TerminalSession): Promise<void> {
  const { platform, command, home, env } = runtime
  if (!command) throw new Error('Hermes is not installed yet.')
  const win = platform === 'win32'
  const dir = join(runtime.userData, 'open-in-terminal')
  const file = randomUUID() + (win ? '.cmd' : platform === 'darwin' ? '.command' : '.sh')
  const launch = terminalLaunch(platform, file, dir, name => onPath(name, env, win))
  const requested = session.cwd ? await canonical(session.cwd, home) : home
  const cwd = (await stat(requested).catch(() => null))?.isDirectory() ? requested : home
  const script = resumeScript(win, command, runtime.hermesHome, { ...session, cwd })
  await mkdir(dir, { recursive: true, mode: 0o700 })
  const path = join(dir, file)
  await writeFile(path, script, { mode: 0o700, flag: 'wx' })
  try {
    await new Promise<void>((resolve, reject) => {
      const child = spawn(launch.command, launch.args, { detached: true, stdio: 'ignore', env, cwd: dir })
      child.once('error', reject)
      child.once('spawn', () => {
        child.unref()
        resolve()
      })
    })
  } catch (error) {
    await unlink(path).catch(() => undefined)
    throw error
  }
}
