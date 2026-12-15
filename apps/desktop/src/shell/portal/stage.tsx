import { WorkspaceToggle } from '../../workspace/panel'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { PortalComposer } from '../../composer/portal-composer'
import type { ComposerSlot } from '../../conversation/chat-view'
import { AgentChip } from '../../conversation/thread'
import { ChatPanes } from '../../panes/chat-panes'
import { NavToggle } from './navigation-sheet'
import { ViewMenu } from '../../panes/view-menu'
import { LandingGreeting } from '../../onboarding/landing-greeting'
import './stage.css'

const composer: ComposerSlot = props => <PortalComposer {...props} />

export const Stage = () => {
  const { t, workspace, bridge } = useServices()
  const detached = bridge.boot.window.kind === 'session'
  const compact = useStore(workspace.layout.viewport) === 'compact'
  return (
    <ChatPanes
      composer={composer}
      header={profile => <AgentChip profile={profile} />}
      landing={
        <>
          <section
            aria-label={t.t('notifications.native.approvalTitle')}
            className="portal-approval-region"
          />
          <LandingGreeting />
        </>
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
