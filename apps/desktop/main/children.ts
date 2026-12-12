/**
 * Every child process the app starts goes through one `ChildRegistry`.
 *
 * The registry records a child before `spawn` returns, refuses new children once it is closed
 * (the app is quitting), and `drain()` stops every child it holds: SIGTERM, then SIGKILL after a
 * grace period, then waits for each exit. So when the app exits, nothing it started is left
 * running (formal/desktop_lifecycle: QuitStopsEveryChild, NoSpawnAfterQuit).
 *
 * The backend a child may start (the gateway) is not a child: it detaches, holds its own lock and
 * outlives the app on purpose. Only the processes we spawn are tracked.
 */

import { spawn as nodeSpawn } from 'node:child_process'
import type { ChildProcess, SpawnOptions } from 'node:child_process'
import type { Readable, Writable } from 'node:stream'

/** The part of a running process the registry needs. */
export interface Process {
  readonly pid: number | undefined
  kill(signal: 'SIGTERM' | 'SIGKILL'): void
  /** Resolves once, when the process has exited (with its code, or null when a signal ended it). */
  readonly exited: Promise<number | null>
  readonly stdin?: Writable | null
  readonly stdout?: Readable | null
  readonly stderr?: Readable | null
}

/**
 * `group: true` starts the child as the leader of its own process group (POSIX) and every signal
 * goes to the whole group, so a script's own children (an installer's git and uv) stop with it.
 */
export type ChildOptions = Omit<SpawnOptions, 'detached'> & { readonly group?: boolean }

export type Spawner = (command: string, args: readonly string[], options: ChildOptions) => Process

export interface Child {
  readonly id: number
  readonly label: string
  readonly process: Process
}

export class SpawnRefused extends Error {
  constructor(label: string) {
    super(`not starting ${label}: Hermes is quitting`)
  }
}

export interface Timers {
  /** Runs `fn` after `ms`; the function it returns cancels that. */
  setTimeout(fn: () => void, ms: number): () => void
}

const nothing = (): void => undefined

export class ChildRegistry {
  readonly #spawner: Spawner
  readonly #timers: Timers
  readonly #graceMs: number
  readonly #children = new Map<number, Child>()
  #nextId = 1
  #open = true
  #draining: Promise<void> | null = null

  constructor(spawner: Spawner, options: { graceMs?: number; timers?: Timers } = {}) {
    this.#spawner = spawner
    this.#graceMs = options.graceMs ?? 3000
    this.#timers = options.timers ?? {
      setTimeout: (fn, ms) => {
        const handle = setTimeout(fn, ms)
        return () => clearTimeout(handle)
      },
    }
  }

  get open(): boolean {
    return this.#open
  }

  get size(): number {
    return this.#children.size
  }

  list(): readonly Child[] {
    return [...this.#children.values()]
  }

  /**
   * Starts and records a child, or throws `SpawnRefused` once the registry is closed. `spawner`
   * starts a different kind of process (an Electron utility process) under the same rules.
   */
  spawn(
    label: string,
    command: string,
    args: readonly string[],
    options: ChildOptions = {},
    spawner: Spawner = this.#spawner,
  ): Child {
    if (!this.#open) throw new SpawnRefused(label)
    const child: Child = { id: this.#nextId++, label, process: spawner(command, args, options) }
    this.#children.set(child.id, child)
    void child.process.exited.then(() => this.#children.delete(child.id))
    return child
  }

  /** Refuses every later spawn. Idempotent. */
  close(): void {
    this.#open = false
  }

  /** Closes the registry and stops every child; resolves when none is left. Runs once. */
  drain(): Promise<void> {
    this.close()
    this.#draining ??= Promise.all(this.list().map(child => this.#stop(child))).then(() => undefined)
    return this.#draining
  }

  async #stop(child: Child): Promise<void> {
    if (!this.#children.has(child.id)) return
    child.process.kill('SIGTERM')
    let cancel = nothing
    const escalate = new Promise<void>(resolve => {
      cancel = this.#timers.setTimeout(() => {
        if (this.#children.has(child.id)) child.process.kill('SIGKILL')
        resolve()
      }, this.#graceMs)
    })
    await Promise.race([child.process.exited, escalate])
    cancel()
    await child.process.exited
  }
}

/**
 * The real spawner: Node's `child_process.spawn`. A child is never detached from the app: a group
 * leader (POSIX only) is still ours, and the registry stops its whole group.
 */
export const nodeSpawner: Spawner = (command, args, { group = false, ...options }) => {
  const asGroup = group && process.platform !== 'win32'
  const child: ChildProcess = nodeSpawn(command, args, { ...options, detached: asGroup })
  const exited = new Promise<number | null>(resolve => {
    child.once('exit', code => resolve(code))
    child.once('error', () => resolve(null))
  })
  return {
    pid: child.pid,
    kill: signal => {
      if (child.exitCode !== null || child.signalCode !== null) return
      if (asGroup && child.pid !== undefined) {
        try {
          process.kill(-child.pid, signal)
          return
        } catch {
          // The group is gone already; fall through to the leader.
        }
      }
      child.kill(signal)
    },
    exited,
    stdin: child.stdin,
    stdout: child.stdout,
    stderr: child.stderr,
  }
}
