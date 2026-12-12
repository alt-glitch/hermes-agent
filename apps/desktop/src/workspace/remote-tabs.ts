import type { Backends } from '../app/backends'
import type { ChatTab } from '../panes/tabs'
import { createFileTabs } from './file-tabs'

type Chat = Pick<ChatTab, 'key' | 'profile'>
interface Group {
  readonly cwd: string
  readonly files: ReturnType<typeof createFileTabs>
  readonly current: () => boolean
  source: string | null
}

/** Keep only relative names and the directory authority. Reopening a hidden
 * panel fetches fresh bytes. A disconnect retires every tab for that profile
 * even if the file panel isn't mounted. */
export const createRemoteTabs = (backends: Pick<Backends, 'attached'>) => {
  const watched = new Map<string, WeakMap<Chat, Group>>()
  return (chat: Chat, cwd: string) => {
    const { profile } = chat
    let chats = watched.get(profile)
    if (!chats) {
      chats = new WeakMap()
      watched.set(profile, chats)
      const online = backends.attached(profile)
      const stop = online.subscribe(() => {
        if (online.get()) return
        watched.delete(profile)
        stop()
      })
    }
    const prior = chats.get(chat)
    if (prior?.cwd === cwd) return prior
    const group: Group = {
      cwd,
      files: createFileTabs(),
      current: () => watched.get(profile)?.get(chat) === group,
      source: null,
    }
    chats.set(chat, group)
    return group
  }
}

export const gatewayPath = (cwd: string, path: string) => {
  const windows = /^[a-z]:[\\/]|^\\\\/i.test(cwd)
  return windows
    ? cwd.replace(/[\\/]+$/, '') + '\\' + path.replaceAll('/', '\\')
    : cwd.replace(/\/+$/, '') + '/' + path
}
