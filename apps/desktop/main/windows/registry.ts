/**
 * Which windows are ours and what each one is. Every window main opens is added here with its
 * role and removed when it closes; nothing else is ever a target. A window that is destroyed but
 * whose `closed` has not run yet is already gone: lookups skip it.
 *
 * Generic over the window handle so the rules are testable without Electron.
 */

import type { WindowKind, WindowRole } from '@hermes/desktop-ipc'

export interface Handle {
  readonly id: number
  isDestroyed(): boolean
}

export interface Entry<H> {
  readonly handle: H
  readonly role: WindowRole
}

export class WindowRegistry<H extends Handle> {
  readonly #entries = new Map<number, Entry<H>>()

  add(handle: H, role: WindowRole): void {
    this.#entries.set(handle.id, { handle, role })
  }

  remove(id: number): void {
    this.#entries.delete(id)
  }

  /** The live window with this id, if it is ours. */
  get(id: number): Entry<H> | null {
    const entry = this.#entries.get(id)
    return entry === undefined || entry.handle.isDestroyed() ? null : entry
  }

  /** Whether this id was opened by us and has not closed, live or not (sender trust). */
  has(id: number): boolean {
    return this.#entries.has(id)
  }

  live(): Entry<H>[] {
    return [...this.#entries.values()].filter(entry => !entry.handle.isDestroyed())
  }

  ofKind(kind: WindowKind): Entry<H>[] {
    return this.live().filter(entry => entry.role.kind === kind)
  }

  /** Every other live window of ours; none when `from` is not one of ours. */
  relayTargets(from: number): H[] {
    if (this.get(from) === null) return []
    return this.live()
      .filter(entry => entry.handle.id !== from)
      .map(entry => entry.handle)
  }
}
