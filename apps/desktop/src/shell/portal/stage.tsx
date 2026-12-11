/**
 * The portal shell's stage: the tab strip and its controls above the open chat, and the chat
 * itself (for now the new-chat landing with its composer).
 */

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { PortalComposer } from '../../composer/portal-composer'
import { NewChat, OpenChat, type ComposerSlot } from '../../conversation/chat-view'
import { AgentChip } from '../../conversation/thread'
import { useNewChatDraft, useTabTitle } from '../../sessions/tab-title'
import { agentName } from './chats-panel'
import { Codicon } from '../../ui/icon'
import { useCommands } from '../../commands/commands'
import { ViewMenu } from '../../panes/view-menu'
import { hasPageView, PageHost } from '../../app/pages'
import { OVERLAY_PAGES } from '../../app/routes'
import './stage.css'

const composer: ComposerSlot = props => <PortalComposer {...props} />

export const Stage = () => {
  const { t, chatsOpen, route: location, backends } = useServices()
  const chatsShown = useStore(chatsOpen)
  const route = useStore(location)
  const title = useTabTitle()
  const typed = useNewChatDraft()
  const { draftProfile, newChat } = useCommands()
  const draft = useStore(draftProfile)
  const agent = agentName(
    route.kind === 'session' ? (route.owner?.profile ?? backends.home()) : backends.home(),
  )
  return (
    <div className="portal-stage">
      <div className="portal-stage-bar">
        <div className="portal-tabs" role="tablist">
          <div aria-label={title} aria-selected className="portal-tab" role="tab" tabIndex={0}>
            <span className="portal-tab-title">
              {route.kind === 'session' ? title : (typed ?? t.t('sidebar.row.untitledPlaceholder'))}
            </span>
            <button
              aria-label={t.t('common.close')}
              className="portal-tab-close"
              onClick={() => newChat()}
              tabIndex={-1}
              type="button"
            >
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
          {/* The right sidebar (files, terminal, git, preview) is not built yet: drawn disabled. */}
          <button
            aria-label={t.t('titlebar.showRightSidebar')}
            className="portal-titlebar-button"
            disabled
            type="button"
          >
            <Codicon name="layout-sidebar-right" />
          </button>
          <ViewMenu className="portal-titlebar-button" />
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
      ) : route.kind === 'page' && hasPageView(route.page) && !OVERLAY_PAGES.has(route.page) ? (
        <div className="portal-stage-body">
          <PageHost route={route} />
        </div>
      ) : (
        <div className="portal-stage-body">
          <section
            aria-label={t.t('notifications.native.approvalTitle')}
            className="portal-approval-region"
          />
          <NewChat composer={composer} key={draft ?? ''} landing={null} profile={draft} />
        </div>
      )}
    </div>
  )
}
