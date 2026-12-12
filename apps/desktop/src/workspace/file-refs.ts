import type { DirEntry } from '@hermes/desktop-ipc'
import { refText } from '../composer/at'
import type { ChatTab } from '../panes/tabs'
import { appendSelection } from './selection'

type Target = Pick<ChatTab, 'profile' | 'route' | 'buffer'>

export const FILE_DRAG = 'application/x-hermes-workspace-entry'

/** Prefer the user's project-relative name. A symlink or different root
 * can put the canonical host path outside the displayed tree. */
export const relativePath = (cwd: string, path: string) => {
  if (!cwd) return path
  const win = /^[a-z]:[\\/]|^\\\\/i.test(cwd)
  const normalize = (value: string) => (win ? value.replaceAll('\\', '/') : value)
  const root = normalize(cwd).replace(/\/+$/u, '') + '/'
  const target = normalize(path)
  const inside = win ? target.toLowerCase().startsWith(root.toLowerCase()) : target.startsWith(root)
  return inside && target.length > root.length ? target.slice(root.length) : path
}

const isLocal = (tab: Target) =>
  tab.route.kind === 'new-chat' || !tab.route.owner || tab.route.owner.connection === 'local'

export const addReference = (tab: Target, entry: DirEntry, cwd: string) => {
  if (!isLocal(tab) || entry.kind === 'other') return false
  const directory = entry.kind === 'directory'
  const path = relativePath(cwd, entry.path) + (directory ? '/' : '')
  const text = refText({ kind: 'path', ref: directory ? 'folder' : 'file', path, label: path })
  tab.buffer.edit(appendSelection(tab.buffer.state.get().draft, text, path, 'ref'))
  return true
}

/** The drag carries a single-use token. Paths stay in this window and are
 * accepted only on the same local profile. A sibling pane may have another
 * working folder, so give that composer the absolute name. */
export const createFileDrag = (local: boolean) => {
  let pending: { token: string; source: Target; cwd: string; entry: DirEntry } | null = null
  const clear = () => {
    pending = null
  }
  const begin = (source: Target, cwd: string, entry: DirEntry) => {
    clear()
    if (!local || !isLocal(source) || entry.kind === 'other') return null
    const token = crypto.randomUUID()
    pending = { token, source, cwd, entry }
    return token
  }
  const start = (transfer: DataTransfer, source: Target, cwd: string, entry: DirEntry) => {
    const token = begin(source, cwd, entry)
    if (!token) return false
    transfer.effectAllowed = 'copy'
    transfer.setData(FILE_DRAG, token)
    return true
  }
  const consume = (token: string, profile: string) => {
    if (!pending || token !== pending.token) return null
    const item = pending
    clear()
    return item.source.profile === profile ? item : null
  }
  const takePath = (token: string, profile: string) => consume(token, profile)?.entry.path ?? null
  const take = (token: string, target: Target) => {
    const item = consume(token, target.profile)
    if (!item) return false
    const { entry, source, cwd } = item
    return addReference(target, entry, source.buffer === target.buffer ? cwd : '')
  }
  return { begin, start, take, takePath, clear }
}
