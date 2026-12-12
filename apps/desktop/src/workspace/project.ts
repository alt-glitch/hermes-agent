/** "Open folder as project" begins a new chat. "Change working directory"
 * moves the existing one. Keep the original profile for the whole picker. */
import type { Services } from '../app/services'
import { s } from '@hermes/desktop-ipc'
import type { KeyValue } from '../core/kv'
import { createStore } from '../core/store'
import type { ChatTab } from '../panes/tabs'

// Git and a native picker can spell the same Windows path differently.
export const directoryKey = (path: string) => {
  const windows = /^[a-z]:[\\/]/i.test(path) || path.startsWith('\\\\') || path.startsWith('//')
  const native = windows ? path.replaceAll('\\', '/').toLowerCase() : path
  return native.replace(/\/+$/, '') || '/'
}
export const samePath = (path: string | null, root: string | null): boolean =>
  !!path && !!root && directoryKey(path) === directoryKey(root)

// Main stores the local opt-in list by root. Read again before writing to
// preserve preferences changed by a different window.
export const createFilePreferences = (kv?: KeyValue) => {
  const reveal = createStore<{ tab: ChatTab; cwd: string; path: string } | null>(null)
  const key = 'hermes.desktop.files.showIgnored'
  const read = () => {
    const decoded = s.parseJsonText(s.array(s.string()), kv?.get(key) ?? '[]')
    return new Set(decoded.ok ? decoded.value.filter(Boolean).map(directoryKey) : [])
  }
  const roots = createStore<ReadonlySet<string>>(read())
  kv?.subscribe(changed => {
    if (changed === key) roots.set(read())
  })
  const set = (cwd: string, show: boolean) => {
    if (!kv || !cwd) return
    const next = read()
    if (show) next.add(directoryKey(cwd))
    else next.delete(directoryKey(cwd))
    kv.set(key, JSON.stringify([...next]))
    roots.set(next)
  }
  return { roots, set, reveal }
}

export const openProject = async (services: Services): Promise<void> => {
  const { workspace, bridge, backends, t, toasts } = services
  if (backends.connection !== 'local') return
  const tab = workspace.tabs.active.get()
  const { route: current, profile } = tab
  if (current.kind === 'session' && current.owner && current.owner.connection !== 'local') return
  const stillHere = () => workspace.tabs.active.get() === tab
  const title = t.t('commandCenter.openFolder')
  try {
    const [pick] = await bridge.invoke('dialog.open', { mode: 'directory', multiple: false, title })
    if (!pick || !stillHere()) return
    const client = await backends.client(profile)
    if (!stillHere()) return
    await client.call('projects.open', { cwd: pick.path })
    if (!stillHere()) return
    workspace.tabs.startIn(profile, pick.path)
    void workspace.projectsFor(profile).reload()
  } catch (error) {
    toasts.show({ kind: 'error', title, message: error instanceof Error ? error.message : String(error) })
  }
}
