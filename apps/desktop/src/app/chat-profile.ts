import { createContext, useContext } from 'react'
import { useStore } from '../core/react'
import type { ChatTab } from '../panes/tabs'
import { useServices } from './services'

/** A split chat keeps its own owner even while the keyboard is in a sibling.
 * Outside a pane (the HUD), the window has just its active conversation. */
export const ChatPane = createContext<ChatTab | null>(null)

export const useChatTab = (): ChatTab => {
  const pane = useContext(ChatPane)
  const { workspace } = useServices()
  return useStore(workspace.tabs.active, current => pane ?? current)
}

export const useChatProfile = (): string => useChatTab().profile
