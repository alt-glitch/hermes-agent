/** The open chat's tab title, the same in both shells. */

import type { ChatTab } from '../panes/tabs'
import { outgoing } from '../composer/draft'
import { useServices } from '../app/services'
import { NONE, type ReadStore } from '../core/store'
import { useStore } from '../core/react'
import type { Transcript } from '../transcript/types'
import { chatName, sessionTitle } from './title'

/** The tab of a chat not yet sent is named this in every language (main: not in the catalog). */
export const NEW_SESSION_TITLE = 'New session'

const NO_TRANSCRIPT: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

/** Its title, else its first prompt, else its list row's name, else the new-chat name. */
export const useTabTitle = (tab: ChatTab): string => {
  const { sessions, t, conversations } = useServices()
  const { route: current, profile } = tab
  const draft = useStore(tab.buffer.state, value =>
    current.kind === 'session' ? '' : outgoing(value.draft).text.trim(),
  )
  const rows = useStore(sessions(profile).state, state => state.value?.sessions ?? NONE)
  const live = current.kind === 'session' ? conversations.peek(profile, current.session) : null
  const named = useStore(live?.transcript ?? NO_TRANSCRIPT, transcript =>
    transcript === null ? null : chatName(transcript),
  )
  if (current.kind !== 'session')
    return draft || (t.shell === 'portal' ? t.t('sidebar.row.untitledPlaceholder') : NEW_SESSION_TITLE)
  const row = rows.find(session => session.id === current.session)
  return named ?? (row === undefined ? NEW_SESSION_TITLE : sessionTitle(row))
}
