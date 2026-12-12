/** The portal shell: rail, chat list, stage, status bar, window controls. */

import { useState } from 'react'

import { PageHost } from '../../app/pages'
import { CompletionHost } from '../../composer/completion'
import { OVERLAY_PAGES } from '../../app/routes'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { GatewayRestartDialog } from '../../gateways/restart-dialog'
import { ChatsPanel } from './chats-panel'
import { Rail } from './rail'
import { ResizePane, LayoutControls } from '../../panes/layout-controls'
import { WorkspacePanel } from '../../workspace/panel'
import { Stage } from './stage'
import { WindowControls } from '../../ui/window-controls'
import { SetupLayer } from '../../onboarding/layer'
import { StatusBar } from './status-bar'
import { Commands } from '../../commands/commands'
import { ToastStack } from '../../notify/toast-stack'
import './portal-shell.css'

export const PortalShell = () => {
  const { t, chatsOpen, clock, bridge, route: location, workspace } = useServices()
  const flipped = useStore(workspace.layout.flipped)
  const style = { '--chat-width': useStore(workspace.layout.chatWidth) + 'px', minWidth: 0 }
  const chatsShown = useStore(chatsOpen)
  const route = useStore(location)
  const overlay = route.kind === 'page' && OVERLAY_PAGES.has(route.page) ? route : null
  const [completionHost, setCompletionHost] = useState<HTMLElement | null>(null)
  return (
    <Commands>
      <CompletionHost.Provider value={completionHost}>
        <div className="portal-shell" data-shell="portal">
          <Rail />
          {overlay === null && (
            <div className="portal-frame" data-flipped={flipped} style={style}>
              {chatsShown && <ChatsPanel now={clock()} />}
              {chatsShown && <ResizePane side="chat" />}
              <Stage />
              <WorkspacePanel />
            </div>
          )}
          <WindowControls bridge={bridge} t={t} />
          <div className="completion-host" ref={setCompletionHost} />
          <SetupLayer />
          <LayoutControls />
          <GatewayRestartDialog />
          {overlay !== null && <PageHost route={overlay} />}
          <StatusBar />
          <section aria-label={t.t('notifications.region')} className="portal-toasts">
            <ToastStack where={null} />
          </section>
        </div>
      </CompletionHost.Provider>
    </Commands>
  )
}
