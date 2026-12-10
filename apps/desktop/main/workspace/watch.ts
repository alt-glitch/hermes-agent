/**
 * Watching a file or folder the preview shows, and telling the window that asked when it changed.
 *
 * Raw events are coalesced (`coalesce`): a burst becomes one `watch.changed`, sent once the
 * burst has been quiet for `quietMs`, and at least every `maxWaitMs` while it lasts, so a
 * storm never floods the window, and the last change of every burst is always reported (the
 * window reads the file after the event, so it sees the final state). A watch whose events pass
 * `stormEvents` within a second stops listening and polls a cheap fingerprint instead (Windows'
 * ReadDirectoryChangesW can deliver hundreds of thousands per second). On macOS every watch
 * polls: closing an FSEvents watch can block the main thread for seconds under disk churn.
 *
 * A file is watched through its folder, filtered by name, so a save that replaces the file
 * (write to a temporary, rename over) is still seen. Watches stop on `watch.stop`, when their
 * window closes, and at quit.
 */

import { randomBytes } from 'node:crypto'
import { watch } from 'node:fs'
import type { FSWatcher } from 'node:fs'
import { readdir, stat } from 'node:fs/promises'
import { basename, dirname } from 'node:path'
import type { FsResult, WatchChange } from '@hermes/desktop-ipc'
import { Outside } from './grants.ts'
import type { Workspaces } from './grants.ts'

export interface CoalesceOptions {
  readonly quietMs: number
  readonly maxWaitMs: number
}

export type Pending =
  | { readonly kind: 'idle' }
  | { readonly kind: 'pending'; readonly first: number; readonly last: number }

export type CoalesceInput =
  | { readonly type: 'event'; readonly at: number }
  | { readonly type: 'wake'; readonly at: number }

export interface CoalesceStep {
  readonly state: Pending
  /** Report a change now. */
  readonly emit: boolean
  /** When to be woken next (a `wake` input), or null for no timer. */
  readonly wakeAt: number | null
}

const IDLE: Pending = { kind: 'idle' }

/** One step of a watch's coalescing; pure, so the property test drives it with generated times. */
export function coalesce(state: Pending, input: CoalesceInput, options: CoalesceOptions): CoalesceStep {
  const due = (first: number, last: number): number =>
    Math.min(last + options.quietMs, first + options.maxWaitMs)
  if (input.type === 'event') {
    const next: Pending =
      state.kind === 'idle'
        ? { kind: 'pending', first: input.at, last: input.at }
        : { kind: 'pending', first: state.first, last: input.at }
    return { state: next, emit: false, wakeAt: due(next.first, next.last) }
  }
  if (state.kind === 'idle') return { state, emit: false, wakeAt: null }
  const at = due(state.first, state.last)
  return input.at >= at ? { state: IDLE, emit: true, wakeAt: null } : { state, emit: false, wakeAt: at }
}

export interface WatchOptions extends CoalesceOptions {
  readonly platform: NodeJS.Platform
  /** Raw events within one second that turn a watch into a poll. */
  readonly stormEvents: number
  readonly pollMs: number
}

export const WATCH_DEFAULTS: Omit<WatchOptions, 'platform'> = {
  quietMs: 150,
  maxWaitMs: 1000,
  stormEvents: 1000,
  pollMs: 2000,
}

interface Live {
  readonly windowId: number
  readonly change: Omit<WatchChange, 'exists'>
  readonly target: string
  close(): void
}

/** A fingerprint of a file or folder that changes when its content or entries do; null if gone. */
async function fingerprint(target: string): Promise<string | null> {
  try {
    const info = await stat(target)
    if (!info.isDirectory()) return `${info.ino}:${info.size}:${info.mtimeMs}:${info.ctimeMs}`
    const names = await readdir(target)
    return `${info.mtimeMs}:${info.ctimeMs}\0${names.toSorted().join('\0')}`
  } catch {
    return null
  }
}

export interface WatchesDeps {
  readonly grants: Workspaces
  readonly options: WatchOptions
  readonly push: (windowId: number, change: WatchChange) => void
  readonly onStorm?: (path: string) => void
}

export class Watches {
  readonly #deps: WatchesDeps
  readonly #live = new Map<string, Live>()

  constructor(deps: WatchesDeps) {
    this.#deps = deps
  }

  get size(): number {
    return this.#live.size
  }

  async start(windowId: number, input: string): Promise<FsResult<string>> {
    let inside
    try {
      inside = await this.#deps.grants.inside(input)
    } catch (error) {
      if (error instanceof Outside) return { ok: false, error: { kind: 'outside', message: error.message } }
      throw error
    }
    const info = await stat(inside.path).catch(() => null)
    if (info === null)
      return { ok: false, error: { kind: 'missing', message: 'That file or folder is gone.' } }
    const id = randomBytes(12).toString('base64url')
    const target = inside.path
    const folder = info.isDirectory()
    const live = this.#watch(
      windowId,
      id,
      target,
      folder ? target : dirname(target),
      folder ? null : basename(target),
    )
    this.#live.set(id, { windowId, change: { id, path: inside.shown }, target, close: live })
    return { ok: true, value: id }
  }

  stop(windowId: number, id: string): void {
    const live = this.#live.get(id)
    if (live === undefined || live.windowId !== windowId) return
    live.close()
    this.#live.delete(id)
  }

  forgetWindow(windowId: number): void {
    for (const [id, live] of this.#live) if (live.windowId === windowId) this.stop(windowId, id)
  }

  closeAll(): void {
    for (const live of this.#live.values()) live.close()
    this.#live.clear()
  }

  /** Starts listening (or polling); returns the function that stops it. */
  #watch(windowId: number, id: string, target: string, folder: string, name: string | null): () => void {
    const { options } = this.#deps
    let state: Pending = IDLE
    let timer: ReturnType<typeof setTimeout> | null = null
    let closed = false
    const report = async (): Promise<void> => {
      const exists = (await stat(target).catch(() => null)) !== null
      const live = this.#live.get(id)
      if (!closed && live !== undefined) this.#deps.push(windowId, { ...live.change, exists })
    }
    const feed = (input: CoalesceInput): void => {
      const step = coalesce(state, input, options)
      state = step.state
      if (timer !== null) clearTimeout(timer)
      timer =
        step.wakeAt === null
          ? null
          : setTimeout(() => feed({ type: 'wake', at: Date.now() }), step.wakeAt - input.at)
      if (step.emit) void report()
    }

    let watcher: FSWatcher | null = null
    let poller: ReturnType<typeof setInterval> | null = null
    const poll = async (): Promise<void> => {
      let last = await fingerprint(target)
      if (closed) return
      poller = setInterval(() => {
        void fingerprint(target).then(now => {
          if (closed || now === last) return undefined
          last = now
          return feed({ type: 'event', at: Date.now() })
        })
      }, options.pollMs)
    }
    let windowStart = Date.now()
    let count = 0
    const toPolling = (): void => {
      watcher?.close()
      watcher = null
      this.#deps.onStorm?.(target)
      void poll()
      // A change in the storm that tripped this may be the one the window waits for.
      feed({ type: 'event', at: Date.now() })
    }
    if (options.platform === 'darwin') void poll()
    else {
      try {
        watcher = watch(folder, (_event, filename) => {
          if (watcher === null || closed) return
          if (name !== null && filename !== null && basename(String(filename)) !== name) return
          const now = Date.now()
          if (now - windowStart >= 1000) {
            windowStart = now
            count = 0
          }
          count += 1
          if (count > options.stormEvents) toPolling()
          else feed({ type: 'event', at: now })
        })
        // The folder went away, or the system ran out of watches: keep watching by polling.
        watcher.on('error', toPolling)
      } catch {
        void poll()
      }
    }
    return () => {
      closed = true
      watcher?.close()
      if (poller !== null) clearInterval(poller)
      if (timer !== null) clearTimeout(timer)
    }
  }
}
