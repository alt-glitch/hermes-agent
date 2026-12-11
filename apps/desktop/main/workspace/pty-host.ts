/**
 * The terminal host: an Electron utility process (a plain Node child in the tests) that owns
 * every pseudo-terminal through node-pty. Argument 1 is node-pty's folder (`dist/native/node-pty`
 * in the app). It talks to main through `process.parentPort` (or Node's IPC channel).
 *
 * Ending a terminal ends its whole terminal session, not just the shell: everything in it gets
 * SIGHUP (as closing a terminal window does), and whatever is still there half a second later
 * gets SIGKILL, so a job that ignores hangups (`nohup`, `trap '' HUP`) does not outlive the tab.
 * A daemon that left the session on purpose (`setsid`) is not ours to end. When the host itself
 * is told to stop (SIGTERM, at quit), it kills every session at once before exiting.
 *
 * Output is batched for a few milliseconds, so a chatty program costs a few messages a frame,
 * not one per write.
 */

import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import type * as NodePtyModule from 'node-pty'
import type { IPty } from 'node-pty'
import type { FromHost, ToHost } from './pty-protocol.ts'
import { toHost } from './pty-protocol.ts'

type NodePty = typeof NodePtyModule

interface Port {
  post(message: FromHost): void
  listen(handler: (message: ToHost) => void): void
}

/** A message from main, or nothing for one this host cannot read (it is dropped). */
const receive = (handler: (message: ToHost) => void, data: unknown): void => {
  const message = toHost.parse(data)
  if (message.ok) handler(message.value)
}

function connect(): Port {
  // Electron types it as always there; in a plain Node child (the tests) it is not.
  const parent: Electron.ParentPort | null | undefined = process.parentPort
  if (parent !== undefined && parent !== null) {
    return {
      // oxlint-disable-next-line unicorn/require-post-message-target-origin -- Electron's parentPort, not a window
      post: message => parent.postMessage(message),
      listen: handler => parent.on('message', event => receive(handler, event.data)),
    }
  }
  // A plain Node child: losing the parent is the same as being told to stop.
  process.once('disconnect', () => stopAll())
  return {
    post: message => void process.send?.(message),
    listen: handler => process.on('message', (message: unknown) => receive(handler, message)),
  }
}

const FLUSH_MS = 4
const FLUSH_BYTES = 64 * 1024
const KILL_GRACE_MS = 500

interface Session {
  readonly pty: IPty
  pending: string
  timer: ReturnType<typeof setTimeout> | null
}

const sessions = new Map<string, Session>()
// Shells that exited: their jobs may still run in the session until main says `kill`.
const exitedLeaders = new Map<string, number>()
const port = connect()
let pty: NodePty | null = null

function load(): NodePty {
  const folder = process.argv[2] ?? join(__dirname, 'native', 'node-pty')
  // oxlint-disable-next-line typescript/consistent-type-assertions -- SAFETY: `require` returns `any`; this is node-pty's own folder, whose types are imported above.
  pty ??= createRequire(join(folder, 'package.json'))(folder) as NodePty
  return pty
}

/**
 * Every process in the terminal session `leader` started, including ones it orphaned. Once the
 * shell has exited its pid may belong to someone else, so it is matched only as a session id
 * (Linux) or a process group (elsewhere), which the kernel does not reuse while they have members.
 */
function members(leader: number): number[] {
  if (process.platform === 'linux') {
    const found: number[] = []
    for (const entry of readdirSync('/proc')) {
      if (!/^\d+$/.test(entry)) continue
      try {
        const stat = readFileSync(`/proc/${entry}/stat`, 'utf8')
        // After the command name: state, ppid, pgrp, session.
        const session = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[3])
        if (session === leader) found.push(Number(entry))
      } catch {
        // Exited while we looked.
      }
    }
    return found
  }
  // macOS: descendants of the shell, and everything in their process groups.
  let table: number[][] = []
  try {
    table = execFileSync('ps', ['-A', '-o', 'pid=,ppid=,pgid='], { encoding: 'utf8', timeout: 2000 })
      .trim()
      .split('\n')
      .map(line => line.trim().split(/\s+/).map(Number))
  } catch {
    return [leader]
  }
  const alive = [...sessions.values()].some(session => session.pty.pid === leader)
  const found = new Set(alive ? [leader] : [])
  for (let grew = true; grew;) {
    grew = false
    for (const [pid = 0, ppid = 0, pgid = 0] of table) {
      if (!found.has(pid) && (found.has(ppid) || found.has(pgid) || pgid === leader)) {
        found.add(pid)
        grew = true
      }
    }
  }
  return [...found]
}

function signal(pids: Iterable<number>, name: 'SIGHUP' | 'SIGKILL'): void {
  for (const pid of pids) {
    try {
      process.kill(pid, name)
    } catch {
      // Already gone.
    }
  }
}

function flush(id: string, session: Session): void {
  if (session.timer !== null) clearTimeout(session.timer)
  session.timer = null
  if (session.pending === '') return
  port.post({ type: 'data', id, data: session.pending })
  session.pending = ''
}

function start(message: Extract<ToHost, { type: 'start' }>): void {
  let terminal: IPty
  try {
    terminal = load().spawn(message.file, [...message.args], {
      name: 'xterm-256color',
      cols: message.cols,
      rows: message.rows,
      cwd: message.cwd,
      env: message.env,
    })
  } catch (error) {
    port.post({
      type: 'failed',
      id: message.id,
      reason: error instanceof Error ? error.message : String(error),
    })
    return
  }
  const session: Session = { pty: terminal, pending: '', timer: null }
  sessions.set(message.id, session)
  terminal.onData(data => {
    session.pending += data
    if (session.pending.length >= FLUSH_BYTES) flush(message.id, session)
    else session.timer ??= setTimeout(() => flush(message.id, session), FLUSH_MS)
  })
  terminal.onExit(({ exitCode, signal: number }) => {
    flush(message.id, session)
    sessions.delete(message.id)
    exitedLeaders.set(message.id, terminal.pid)
    port.post({ type: 'exit', id: message.id, code: exitCode, signal: number ? String(number) : null })
  })
  port.post({ type: 'started', id: message.id, pid: terminal.pid })
}

function kill(id: string): void {
  const session = sessions.get(id)
  const leader = session?.pty.pid ?? exitedLeaders.get(id)
  exitedLeaders.delete(id)
  if (leader === undefined) return port.post({ type: 'killed', id })
  if (process.platform === 'win32') {
    // ConPTY ends every process attached to the console with it.
    session?.pty.kill()
    return port.post({ type: 'killed', id })
  }
  const first = members(leader)
  signal(first, 'SIGHUP')
  setTimeout(() => {
    signal(new Set([...first, ...members(leader)]), 'SIGKILL')
    port.post({ type: 'killed', id })
  }, KILL_GRACE_MS)
}

function stopAll(): void {
  for (const session of sessions.values()) {
    if (process.platform === 'win32') session.pty.kill()
    else signal(members(session.pty.pid), 'SIGKILL')
  }
  if (process.platform !== 'win32')
    for (const leader of exitedLeaders.values()) signal(members(leader), 'SIGKILL')
  process.exit(0)
}

process.once('SIGTERM', stopAll)
port.listen(message => {
  switch (message.type) {
    case 'start':
      return start(message)
    case 'write':
      return sessions.get(message.id)?.pty.write(message.data)
    case 'resize':
      return sessions.get(message.id)?.pty.resize(message.cols, message.rows)
    case 'kill':
      return kill(message.id)
  }
})
