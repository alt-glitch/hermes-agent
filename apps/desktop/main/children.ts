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
import type { Readable } from 'node:stream'

/** The part of a running process the registry needs. */
export interface Process {
  readonly pid: number | undefined
  kill(signal: 'SIGTERM' | 'SIGKILL'): void
  /** Resolves once, when the process has exited (with its code, or null when a signal ended it). */
  readonly exited: Promise<number | null>
  readonly stdout?: Readable | null
  readonly stderr?: Readable | null
}

export type Spawner = (command: string, args: readonly string[], options: SpawnOptions) => Process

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
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(handle: unknown): void
}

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
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: handle => clearTimeout(handle as ReturnType<typeof setTimeout>),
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

  /** Starts and records a child, or throws `SpawnRefused` once the registry is closed. */
  spawn(label: string, command: string, args: readonly string[], options: SpawnOptions = {}): Child {
    if (!this.#open) throw new SpawnRefused(label)
    const child: Child = { id: this.#nextId++, label, process: this.#spawner(command, args, options) }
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
    let timer: unknown
    const escalate = new Promise<void>(resolve => {
      timer = this.#timers.setTimeout(() => {
        if (this.#children.has(child.id)) child.process.kill('SIGKILL')
        resolve()
      }, this.#graceMs)
    })
    await Promise.race([child.process.exited, escalate])
    this.#timers.clearTimeout(timer)
    await child.process.exited
  }
}

/** The real spawner: Node's `child_process.spawn`, never detached, so the child is ours to stop. */
export const nodeSpawner: Spawner = (command, args, options) => {
  const child: ChildProcess = nodeSpawn(command, args, { ...options, detached: false })
  const exited = new Promise<number | null>(resolve => {
    child.once('exit', code => resolve(code))
    child.once('error', () => resolve(null))
  })
  return {
    pid: child.pid,
    kill: signal => {
      if (child.exitCode === null && child.signalCode === null) child.kill(signal)
    },
    exited,
    stdout: child.stdout,
    stderr: child.stderr,
  }
}
