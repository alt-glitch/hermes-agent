/**
 * localStorage as several windows see it: one shared map, and per window a queue of change
 * notifications that the test delivers late, out of order, or never.
 */

import type { KeyValue } from '../../../src/core/kv'

export interface SharedStorage {
  readonly data: Map<string, string>
  view(window: string): KeyValue
  /** Deliver the window's oldest pending notification, or drop it. */
  deliver(window: string, drop: boolean): void
  pendingFor(window: string): number
}

export const sharedStorage = (): SharedStorage => {
  const data = new Map<string, string>()
  const queues = new Map<string, string[]>()
  const listeners = new Map<string, Set<(key: string) => void>>()
  const notifyOthers = (writer: string, key: string): void => {
    for (const [window, queue] of queues) if (window !== writer) queue.push(key)
  }
  return {
    data,
    view: window => {
      queues.set(window, queues.get(window) ?? [])
      return {
        get: key => data.get(key) ?? null,
        set: (key, value) => {
          data.set(key, value)
          notifyOthers(window, key)
        },
        remove: key => {
          data.delete(key)
          notifyOthers(window, key)
        },
        keys: prefix => [...data.keys()].filter(key => key.startsWith(prefix)),
        subscribe: listener => {
          const set = listeners.get(window) ?? new Set()
          set.add(listener)
          listeners.set(window, set)
          return () => set.delete(listener)
        }
      }
    },
    deliver: (window, drop) => {
      const key = queues.get(window)?.shift()
      if (key === undefined || drop) return
      for (const listener of listeners.get(window) ?? []) listener(key)
    },
    pendingFor: window => queues.get(window)?.length ?? 0
  }
}
