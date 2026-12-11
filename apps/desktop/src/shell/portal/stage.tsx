/**
 * The portal shell's stage: the tab strip and its controls above the open chat, and the chat
 * itself (for now the new-chat landing with its composer).
 */

import { useServices } from '../../app/services'
import { NONE } from '../../core/store'
import { useStore } from '../../core/react'
import { PortalComposer } from '../../composer/portal-composer'
import { NewChat, OpenChat, type ComposerSlot } from '../../conversation/chat-view'
import { AgentChip } from '../../conversation/thread'
import { sessionTitle } from '../../sessions/title'
import { agentName } from './chats-panel'
import { Codicon } from '../../ui/icon'
import './stage.css'

/** The tab of a chat not yet sent is named this in every language (it is not in the catalog). */
const NEW_SESSION_TITLE = 'New session'

const composer: ComposerSlot = props => <PortalComposer {...props} />

/** The open chat's tab title: its stored title, else its first message, else the new-chat name. */
const useTabTitle = (): string => {
  const { route, sessions, backends, conversations } = useServices()
  const current = useStore(route)
  const profile = current.kind === 'session' ? (current.owner?.profile ?? backends.home()) : backends.home()
  const rows = useStore(sessions(profile).state, state => state.value?.sessions ?? NONE)
  const live = current.kind === 'session' ? conversations.peek(profile, current.session as never) : null
  const header = useStore(live?.transcript ?? EMPTY, t => (t === null ? null : t.header))
  const firstPrompt = useStore(live?.transcript ?? EMPTY, t =>
    t === null ? null : ([...t.pending.values()][0]?.text ?? null),
  )
  if (current.kind !== 'session') return NEW_SESSION_TITLE
  if (header !== null) return sessionTitle(header)
  const row = rows.find(session => session.id === current.session)
  if (row !== undefined) return sessionTitle(row)
  return firstPrompt ?? NEW_SESSION_TITLE
}

const EMPTY = { get: () => null, subscribe: () => () => undefined }

export const Stage = () => {
  const { t, chatsOpen, route: location, backends } = useServices()
  const chatsShown = useStore(chatsOpen)
  const route = useStore(location)
  const title = useTabTitle()
  const agent = agentName(
    route.kind === 'session' ? (route.owner?.profile ?? backends.home()) : backends.home(),
  )
  return (
    <div className="portal-stage">
      <div className="portal-stage-bar">
        <div className="portal-tabs" role="tablist">
          <div aria-label={title} aria-selected className="portal-tab" role="tab" tabIndex={0}>
            <span className="portal-tab-title">
              {route.kind === 'session' ? title : t.t('sidebar.row.untitledPlaceholder')}
            </span>
            <button aria-label={t.t('common.close')} className="portal-tab-close" tabIndex={-1} type="button">
              <Codicon name="close" />
            </button>
          </div>
        </div>
        <div className="portal-stage-tools">
          <button
            aria-expanded={chatsShown}
            aria-label={chatsShown ? t.t('simplifiedAgents.hideChats') : t.t('simplifiedAgents.showChats')}
            className="portal-titlebar-button"
            onClick={() => chatsOpen.set(!chatsShown)}
            type="button"
          >
            <Codicon name="layout-sidebar-left-off" />
          </button>
          <button
            aria-label={t.t('titlebar.showRightSidebar')}
            className="portal-titlebar-button"
            type="button"
          >
            <Codicon name="layout-sidebar-right" />
          </button>
          <button
            aria-label={t.t('keybinds.categories.view')}
            className="portal-titlebar-button"
            type="button"
          >
            <Codicon name="chevron-down" />
          </button>
        </div>
      </div>
      {route.kind === 'session' ? (
        <div className="portal-stage-body portal-stage-chat">
          <OpenChat
            composer={composer}
            header={<AgentChip name={agent} profile={route.owner?.profile ?? backends.home()} />}
            key={route.session}
            route={route}
          />
        </div>
      ) : (
        <div className="portal-stage-body">
          <section
            aria-label={t.t('notifications.native.approvalTitle')}
            className="portal-approval-region"
          />
          <NewChat composer={composer} landing={null} />
        </div>
      )}
    </div>
  )
}
