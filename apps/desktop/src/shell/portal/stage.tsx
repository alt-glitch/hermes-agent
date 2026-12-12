import { WorkspaceToggle } from '../../workspace/panel'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { PortalComposer } from '../../composer/portal-composer'
import type { ComposerSlot } from '../../conversation/chat-view'
import { AgentChip } from '../../conversation/thread'
import { ChatPanes } from '../../panes/chat-panes'
import { agentName } from './chats-panel'
import { NavToggle } from './navigation-sheet'
import { ViewMenu } from '../../panes/view-menu'
import './stage.css'

const composer: ComposerSlot = props => <PortalComposer {...props} />

export const Stage = () => {
  const { t, workspace, bridge } = useServices()
  const detached = bridge.boot.window.kind === 'session'
  const compact = useStore(workspace.layout.viewport) === 'compact'
  return (
    <ChatPanes
      composer={composer}
      header={profile => <AgentChip name={agentName(profile)} profile={profile} />}
      landing={
        <section aria-label={t.t('notifications.native.approvalTitle')} className="portal-approval-region" />
      }
      leading={!detached && compact && <NavToggle compact />}
      tools={
        <div className="portal-stage-tools">
          {!detached && !compact && <NavToggle />}
          <WorkspaceToggle className="portal-titlebar-button" />
          <ViewMenu className="portal-titlebar-button" />
        </div>
      }
    />
  )
}
