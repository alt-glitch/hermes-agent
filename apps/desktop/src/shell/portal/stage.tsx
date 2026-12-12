import { WorkspaceToggle } from '../../workspace/panel'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { PortalComposer } from '../../composer/portal-composer'
import type { ComposerSlot } from '../../conversation/chat-view'
import { AgentChip } from '../../conversation/thread'
import { ChatPanes } from '../../panes/chat-panes'
import { agentName } from './chats-panel'
import { Codicon } from '../../ui/icon'
import { ViewMenu } from '../../panes/view-menu'
import './stage.css'

const composer: ComposerSlot = props => <PortalComposer {...props} />

export const Stage = () => {
  const { t, chatsOpen } = useServices()
  const chatsShown = useStore(chatsOpen)
  return (
    <ChatPanes
      composer={composer}
      header={profile => <AgentChip name={agentName(profile)} profile={profile} />}
      landing={
        <section aria-label={t.t('notifications.native.approvalTitle')} className="portal-approval-region" />
      }
      tools={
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
          <WorkspaceToggle className="portal-titlebar-button" />
          <ViewMenu className="portal-titlebar-button" />
        </div>
      }
    />
  )
}
