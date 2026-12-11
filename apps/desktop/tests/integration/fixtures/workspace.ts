/**
 * What the workspace tests share: scratch folders, a git environment that ignores the machine's
 * own git config, the terminal host started as a plain Node child (the app starts it as an
 * Electron utility process; the host speaks both), and reading the process table.
 */

import { spawn } from 'node:child_process'
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  readlinkSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import type { Spawner } from '../../../main/children.ts'
import type { FromHost, ToHost } from '../../../main/workspace/pty-protocol.ts'
import type { HostPort, LaunchHost } from '../../../main/workspace/terminal.ts'
import type { Logger } from '../../../main/log.ts'

export const TMP = join(
  process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main',
  'feat',
)
export const DESKTOP = join(import.meta.dir, '..', '..', '..')
export const HOST_SCRIPT = join(DESKTOP, 'main', 'workspace', 'pty-host.ts')
export const PTY_MODULE = join(DESKTOP, 'node_modules', 'node-pty')

export const silent: Logger = { debug() {}, info() {}, warn() {}, error() {}, flush() {} }

export function scratch(prefix: string): string {
  mkdirSync(TMP, { recursive: true })
  return mkdtempSync(join(TMP, `${prefix}-`))
}

/** A git environment of its own: a private HOME with an identity, no system config. */
export function gitEnv(dir: string): NodeJS.ProcessEnv {
  const home = join(dir, 'git-home')
  mkdirSync(home, { recursive: true })
  writeFileSync(
    join(home, '.gitconfig'),
    '[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n',
  )
  return { PATH: process.env['PATH'] ?? '', HOME: home, GIT_CONFIG_NOSYSTEM: '1', LANG: 'C.UTF-8' }
}

export function script(path: string, body: string): string {
  writeFileSync(path, `#!/bin/sh\n${body}\n`)
  chmodSync(path, 0o755)
  return path
}

const ignore = (): void => undefined

/** The terminal host as a Node child with an IPC channel, through the registry. */
export function nodeHost(hostScript = HOST_SCRIPT, ptyModule = PTY_MODULE): LaunchHost {
  return children => {
    const listeners: ((message: FromHost) => void)[] = []
    let send: (message: ToHost) => void = ignore
    const spawner: Spawner = (command, args) => {
      const child = spawn(command, [...args], {
        stdio: ['ignore', 'ignore', 'inherit', 'ipc'],
        serialization: 'json',
      })
      send = message => void child.send(message)
      child.on('message', message => {
        for (const listener of listeners) listener(message as FromHost)
      })
      const exited = new Promise<number | null>(resolve => child.once('exit', code => resolve(code)))
      return {
        pid: child.pid,
        kill: signal => {
          if (child.exitCode === null && child.signalCode === null) child.kill(signal)
        },
        exited,
      }
    }
    const child = children.spawn('terminal host', 'node', [hostScript, ptyModule], {}, spawner)
    const port: HostPort = { post: message => send(message), onMessage: fn => void listeners.push(fn) }
    return { child, port }
  }
}

/** Running (not a zombie, not gone). */
export function alive(pid: number): boolean {
  try {
    const state = readFileSync(`/proc/${pid}/stat`, 'utf8').split(') ')[1]?.[0]
    return state !== undefined && state !== 'Z'
  } catch {
    return false
  }
}

/** Every live process whose session id (or, with `group`, process group) is `id`. */
export function membersOf(id: number, by: 'session' | 'group'): number[] {
  const found: number[] = []
  for (const entry of readdirSync('/proc')) {
    if (!/^\d+$/.test(entry)) continue
    try {
      const stat = readFileSync(`/proc/${entry}/stat`, 'utf8')
      const fields = stat.slice(stat.lastIndexOf(')') + 2).split(' ')
      if (Number(fields[by === 'session' ? 3 : 2]) === id && alive(Number(entry))) found.push(Number(entry))
    } catch {
      // Gone while we looked.
    }
  }
  return found
}

/** `pid` and every live process descended from it. */
export function treeOf(pid: number): number[] {
  const parent = new Map<number, number>()
  for (const entry of readdirSync('/proc')) {
    if (!/^\d+$/.test(entry)) continue
    try {
      const stat = readFileSync(`/proc/${entry}/stat`, 'utf8')
      parent.set(Number(entry), Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[1]))
    } catch {
      // Gone while we looked.
    }
  }
  const found = new Set([pid])
  for (let grew = true; grew;) {
    grew = false
    for (const [child, ppid] of parent) {
      if (!found.has(child) && found.has(ppid)) {
        found.add(child)
        grew = true
      }
    }
  }
  return [...found].filter(alive)
}

/** SIGKILLs every process whose working folder is under `dir` (what a failed run left). */
export function killUnder(dir: string): void {
  for (const entry of readdirSync('/proc')) {
    if (!/^\d+$/.test(entry)) continue
    try {
      if (readlinkSync(`/proc/${entry}/cwd`).startsWith(dir)) process.kill(Number(entry), 'SIGKILL')
    } catch {
      // Not ours, or gone.
    }
  }
}

export async function eventually(check: () => boolean, ms: number): Promise<boolean> {
  const deadline = Date.now() + ms
  while (Date.now() < deadline) {
    if (check()) return true
    await Bun.sleep(25)
  }
  return check()
}
