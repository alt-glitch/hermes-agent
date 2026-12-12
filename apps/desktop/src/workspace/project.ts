/** "Open folder as project" begins a new chat. "Change working directory"
 * moves the existing one. Keep the original profile for the whole picker. */
import type { Services } from '../app/services'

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
