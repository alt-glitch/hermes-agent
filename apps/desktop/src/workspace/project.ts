/** "Open folder as project" begins a new chat. "Change working directory"
 * moves the existing one. Keep the original profile for the whole picker. */
import type { Services } from '../app/services'

export const openProject = async (services: Services, newChat: () => void): Promise<void> => {
  const { chat, workspace, bridge, backends, t, toasts } = services
  const current = chat.get()
  if (current.kind === 'session' && current.owner && current.owner.connection !== 'local') return
  const owner = workspace.draftProfile.get()
  const profile = (current.kind === 'session' ? current.owner?.profile : owner) ?? backends.home()
  const stillHere = () => current === chat.get() && owner === workspace.draftProfile.get()
  const title = t.t('commandCenter.openFolder')
  try {
    const [pick] = await bridge.invoke('dialog.open', { mode: 'directory', multiple: false, title })
    if (!pick || !stillHere()) return
    const client = await backends.client(profile)
    if (!stillHere()) return
    await client.call('projects.open', { cwd: pick.path })
    if (!stillHere()) return
    newChat()
    workspace.draft.set({ profile, cwd: pick.path })
    void workspace.projects.load(profile)
  } catch (error) {
    toasts.show({ kind: 'error', title, message: error instanceof Error ? error.message : String(error) })
  }
}
