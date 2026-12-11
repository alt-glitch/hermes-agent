/**
 * Latest-wins state for anything read from the backend (T7). A resource belongs to a scope
 * (an owner, a route, a reconnect generation). Only the reply to the newest request issued
 * for the current scope may commit; a pushed value supersedes every request issued before it;
 * changing scope supersedes everything. Superseded requests are aborted.
 */

import { createStore, type ReadStore } from './store'

export type ResourceState<T> =
  | { readonly status: 'idle'; readonly scope: string | null; readonly value: T | null }
  | { readonly status: 'loading'; readonly scope: string; readonly value: T | null }
  | { readonly status: 'ready'; readonly scope: string; readonly value: T }
  | { readonly status: 'failed'; readonly scope: string; readonly value: T | null; readonly error: unknown }

export interface Resource<T> {
  readonly state: ReadStore<ResourceState<T>>
  /** Read for `scope`. A scope different from the current one drops the current value. */
  load(scope: string): Promise<void>
  /** A value the backend pushed for `scope`; it beats every reply to an earlier request. */
  push(scope: string, value: T): void
}

export const createResource = <T>(fetch: (scope: string, signal: AbortSignal) => Promise<T>): Resource<T> => {
  const state = createStore<ResourceState<T>>({ status: 'idle', scope: null, value: null })
  let generation = 0
  let inflight: AbortController | null = null

  const supersede = (): number => {
    inflight?.abort()
    inflight = null
    generation += 1
    return generation
  }

  const kept = (scope: string): T | null => {
    const current = state.get()
    return current.scope === scope ? current.value : null
  }

  return {
    state,
    load: async scope => {
      const mine = supersede()
      const controller = new AbortController()
      inflight = controller
      state.set({ status: 'loading', scope, value: kept(scope) })
      try {
        const value = await fetch(scope, controller.signal)
        if (mine === generation) state.set({ status: 'ready', scope, value })
      } catch (error) {
        if (mine === generation) state.set({ status: 'failed', scope, value: kept(scope), error })
      } finally {
        if (inflight === controller) inflight = null
      }
    },
    push: (scope, value) => {
      const current = state.get()
      if (current.scope !== null && current.scope !== scope) return
      supersede()
      state.set({ status: 'ready', scope, value })
    },
  }
}
