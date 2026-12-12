/** A confirmed rename keeps the same chats, including drafts with no visible tab.
 * Pending wire requests, terminal handles and browser guests never change owners. */
import { draftStorageKey } from '../composer/drafts'
import { owner, ownerKey } from '../core/ids'
import type { KeyValue } from '../core/kv'

export const profileChange = (kv: KeyValue, connection: string, from: string, to?: string) => {
  const source = ownerKey(owner(connection, from)) + '/'
  const target = to ? ownerKey(owner(connection, to)) + '/' : null
  const prefixes = ['', 'fresh:'].map(kind => ({
    before: kind + source,
    after: target ? kind + target : null,
  }))
  const rename = (key: string) => {
    for (const { before, after } of prefixes) {
      if (key.startsWith(before)) return after && after + key.slice(before.length)
    }
    return key
  }
  const drafts = () =>
    prefixes.flatMap(({ before, after }) =>
      kv.keys(draftStorageKey(before)).flatMap(key => {
        const value = kv.get(key)
        if (value === null) return []
        const destination = after && draftStorageKey(after) + key.slice(draftStorageKey(before).length)
        const existing = destination ? kv.get(destination) : null
        if (existing !== null && value !== existing)
          throw new Error('A different saved draft uses that agent name. Choose another name.')
        return [{ key, destination, value }]
      }),
    )
  const copyDrafts = () => {
    const rows = drafts()
    // Keep every source intact until the tab strip itself is saved. A storage
    // failure can then be retried without discarding the only copy of a draft.
    for (const { destination, value } of rows) if (destination) kv.set(destination, value)
    return () => {
      for (const { key, value } of rows) if (kv.get(key) === value) kv.remove(key)
    }
  }
  return { rename, drafts, copyDrafts }
}
