/**
 * One app instance per user-data directory.
 *
 * On Linux and Windows the primary holds a socket the kernel names and releases: an abstract
 * Unix socket (Linux) or a named pipe (Windows). Binding it is the lock, and the kernel frees it
 * when the holder's last descriptor closes, which happens before a process can become a zombie.
 * So there is no lock file to judge stale and no liveness guess to race on (formal/
 * desktop_lifecycle: OneAppInstance; `main` broke a stale `SingletonLock` by unlinking it, and two
 * launches could both do that and both come up primary). The same socket carries a second
 * launch's argv to the primary.
 *
 * macOS keeps Electron's `requestSingleInstanceLock` (Chromium takes a kernel `flock` there), wired
 * in `entry.ts`.
 */

import { createHash } from 'node:crypto'
import { createConnection, createServer } from 'node:net'
import type { Server, Socket } from 'node:net'

export interface Launch {
  readonly argv: readonly string[]
  readonly cwd: string
}

export type Claim =
  | { readonly role: 'primary'; readonly lock: InstanceLock }
  /** `delivered` is false when the primary held the lock but did not acknowledge in time. */
  | { readonly role: 'secondary'; readonly delivered: boolean }

const ACK = 'ok\n'
const MAX_LAUNCH_BYTES = 256 * 1024

export function lockAddress(userDataDir: string, platform: NodeJS.Platform): string {
  const digest = createHash('sha256').update(userDataDir).digest('hex').slice(0, 32)
  return platform === 'win32' ? `\\\\.\\pipe\\hermes-desktop-${digest}` : `\0hermes-desktop-${digest}`
}

/** The primary's side: launches handed over by later starts, queued until someone listens. */
export class InstanceLock {
  readonly #server: Server
  readonly #queued: Launch[] = []
  #listener: ((launch: Launch) => void) | null = null

  constructor(server: Server) {
    this.#server = server
    server.on('connection', socket => this.#accept(socket))
  }

  onLaunch(listener: (launch: Launch) => void): void {
    this.#listener = listener
    for (const launch of this.#queued.splice(0)) listener(launch)
  }

  release(): Promise<void> {
    return new Promise(resolve => this.#server.close(() => resolve()))
  }

  #accept(socket: Socket): void {
    let buffer = ''
    socket.setEncoding('utf8')
    socket.on('error', () => socket.destroy())
    socket.on('data', (chunk: string) => {
      buffer += chunk
      if (buffer.length > MAX_LAUNCH_BYTES) return void socket.destroy()
      const end = buffer.indexOf('\n')
      if (end < 0) return
      const launch = parseLaunch(buffer.slice(0, end))
      socket.end(ACK)
      if (launch === null) return
      if (this.#listener === null) this.#queued.push(launch)
      else this.#listener(launch)
    })
  }
}

function parseLaunch(line: string): Launch | null {
  try {
    const value: unknown = JSON.parse(line)
    if (typeof value !== 'object' || value === null) return null
    const { argv, cwd } = value as Record<string, unknown>
    if (!Array.isArray(argv) || !argv.every(a => typeof a === 'string') || typeof cwd !== 'string')
      return null
    return { argv: argv as string[], cwd }
  } catch {
    return null
  }
}

const listen = (address: string): Promise<Server | 'taken'> =>
  new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', (error: NodeJS.ErrnoException) => {
      if (error.code === 'EADDRINUSE') resolve('taken')
      else reject(error)
    })
    server.listen({ path: address }, () => resolve(server))
  })

/** Hands `launch` to the primary. 'gone' means the holder vanished between bind and connect. */
const handOver = (
  address: string,
  launch: Launch,
  timeoutMs: number,
): Promise<'delivered' | 'gone' | 'silent'> =>
  new Promise(resolve => {
    const socket = createConnection({ path: address })
    let reply = ''
    const timer = setTimeout(() => finish('silent'), timeoutMs)
    const finish = (outcome: 'delivered' | 'gone' | 'silent'): void => {
      clearTimeout(timer)
      socket.destroy()
      resolve(outcome)
    }
    socket.setEncoding('utf8')
    socket.on('connect', () => socket.write(`${JSON.stringify(launch)}\n`))
    socket.on('data', (chunk: string) => {
      reply += chunk
      if (reply.startsWith(ACK)) finish('delivered')
    })
    socket.on('error', (error: NodeJS.ErrnoException) =>
      finish(error.code === 'ECONNREFUSED' || error.code === 'ENOENT' ? 'gone' : 'silent'),
    )
  })

/** Becomes the primary, or hands this launch to the primary that already is. */
export async function claimInstance(
  address: string,
  launch: Launch,
  options: { timeoutMs?: number; attempts?: number } = {},
): Promise<Claim> {
  const { timeoutMs = 5000, attempts = 5 } = options
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    // oxlint-disable-next-line no-await-in-loop -- each attempt depends on the last one's outcome
    const bound = await listen(address)
    if (bound !== 'taken') return { role: 'primary', lock: new InstanceLock(bound) }
    // oxlint-disable-next-line no-await-in-loop
    const outcome = await handOver(address, launch, timeoutMs)
    if (outcome !== 'gone') return { role: 'secondary', delivered: outcome === 'delivered' }
  }
  return { role: 'secondary', delivered: false }
}
