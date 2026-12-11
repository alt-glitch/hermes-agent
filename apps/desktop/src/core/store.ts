/**
 * The one state primitive. A store holds an immutable value; `set` replaces it and notifies
 * subscribers when it changed. Feature stores are built from it in the composition root
 * and handed down; nothing here is module-level state.
 */

export type Listener = () => void
export type Unsubscribe = () => void

export interface ReadStore<T> {
  get(): T
  subscribe(listener: Listener): Unsubscribe
}

export interface Store<T> extends ReadStore<T> {
  set(next: T): void
  update(edit: (current: T) => T): void
}

export const createStore = <T>(initial: T): Store<T> => {
  let value = initial
  const listeners = new Set<Listener>()
  const set = (next: T): void => {
    if (Object.is(next, value)) return
    value = next
    // A listener may unsubscribe others while we notify: notify the set as it was.
    for (const listener of Array.from(listeners)) listener()
  }
  return {
    get: () => value,
    set,
    update: edit => set(edit(value)),
    subscribe: listener => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
  }
}

/** A read-only view of a store through a selector, recomputed only when the source changes. */
export const derive = <S, T>(source: ReadStore<S>, select: (value: S) => T): ReadStore<T> => {
  let last: { from: S; value: T } | null = null
  const get = (): T => {
    const from = source.get()
    if (last === null || !Object.is(last.from, from)) last = { from, value: select(from) }
    return last.value
  }
  return { get, subscribe: source.subscribe }
}

/**
 * Several stores read as one: the list of their values, the same list until one of them changes, so
 * React (and its compiler's memoization) sees a change exactly when a member's value changed.
 */
export const combine = <T>(sources: readonly ReadStore<T>[]): ReadStore<readonly T[]> => {
  let last: readonly T[] = NONE
  const get = (): readonly T[] => {
    const values = sources.map(source => source.get())
    if (values.length !== last.length || values.some((value, i) => !Object.is(value, last[i]))) last = values
    return last
  }
  const subscribe = (listener: Listener): Unsubscribe => {
    const stops = sources.map(source => source.subscribe(listener))
    return () => stops.forEach(stop => stop())
  }
  return { get, subscribe }
}

/**
 * The one empty list. A selector must return the same value for the same state, or React
 * renders forever: `value?.items ?? []` makes a new array each call, `?? NONE` does not.
 */
export const NONE: readonly never[] = Object.freeze([])
