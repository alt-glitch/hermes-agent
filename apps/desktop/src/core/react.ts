/** React's view of the one state primitive. */

import { useCallback, useSyncExternalStore } from 'react'

import type { ReadStore } from './store'

/** The store's value, or a part of it; re-renders only when that part changes (by `Object.is`). */
export function useStore<T>(store: ReadStore<T>): T
export function useStore<T, S>(store: ReadStore<T>, select: (value: T) => S): S
export function useStore<T, S>(store: ReadStore<T>, select?: (value: T) => S): T | S {
  const get = useCallback(() => (select === undefined ? store.get() : select(store.get())), [store, select])
  return useSyncExternalStore(store.subscribe, get, get)
}
