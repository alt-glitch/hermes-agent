/**
 * The renderer's synchronous key-value storage (localStorage in the app). Other windows of
 * the app write to the same storage; `subscribe` reports keys they changed.
 */

import type { Unsubscribe } from './store'

export interface KeyValue {
  get(key: string): string | null
  set(key: string, value: string): void
  remove(key: string): void
  keys(prefix: string): string[]
  subscribe(listener: (key: string) => void): Unsubscribe
}

/** Storage for one window, kept in memory (tests, the judge, a window without storage). */
export const memoryKeyValue = (): KeyValue => {
  const data = new Map<string, string>()
  return {
    get: key => data.get(key) ?? null,
    set: (key, value) => void data.set(key, value),
    remove: key => void data.delete(key),
    keys: prefix => [...data.keys()].filter(key => key.startsWith(prefix)),
    subscribe: () => () => undefined,
  }
}

/** localStorage, with other windows' writes reported through the `storage` event. */
export const browserKeyValue = (storage: Storage, target: Window): KeyValue => ({
  get: key => storage.getItem(key),
  set: (key, value) => storage.setItem(key, value),
  remove: key => storage.removeItem(key),
  keys: prefix =>
    Array.from({ length: storage.length }, (_, i) => storage.key(i) ?? '').filter(key =>
      key.startsWith(prefix),
    ),
  subscribe: listener => {
    const onStorage = (event: StorageEvent): void => {
      if (event.storageArea === storage && event.key !== null) listener(event.key)
    }
    target.addEventListener('storage', onStorage)
    return () => target.removeEventListener('storage', onStorage)
  },
})
