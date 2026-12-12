import { useStore } from '../core/react'
import { useServices } from './services'

/** Resolve the same agent for attachments, slash commands and @ paths as for the eventual send. */
export const useChatProfile = (): string => {
  const { chat, workspace, backends } = useServices()
  const current = useStore(chat)
  const draft = useStore(workspace.draftProfile)
  return (current.kind === 'session' ? current.owner?.profile : draft) ?? backends.home()
}
