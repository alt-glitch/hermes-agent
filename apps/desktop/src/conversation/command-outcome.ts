/** What a slash command typed in a chat leaves the window to do: open the chat it opened, put its
 * text in the composer (`/undo` hands the taken-back prompt over for editing, main's prefill). */

import { useCallback } from 'react'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { emptyDraft, insertText } from '../composer/draft'
import type { CommandOutcome, LiveSession } from '../session/live'

export const useCommandOutcome = (live: LiveSession): ((outcome: CommandOutcome | null) => void) => {
  const tab = useChatTab()
  const { navigate } = useServices()
  return useCallback(
    outcome => {
      if (outcome === null) return
      if (outcome.draft !== null) tab.buffer.restore(insertText(emptyDraft, 0, outcome.draft), [])
      if (outcome.session !== null && outcome.session !== live.id)
        navigate({
          kind: 'session',
          session: outcome.session,
          owner: tab.route.kind === 'session' ? tab.route.owner : null,
        })
    },
    [live, tab, navigate],
  )
}
