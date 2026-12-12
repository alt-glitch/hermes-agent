/** The portal shell: rail, chat list, stage, status bar, window controls. */

import { useState } from 'react'

import { PageHost } from '../../app/pages'
import { CompletionHost } from '../../composer/completion'
import { OVERLAY_PAGES } from '../../app/routes'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { ChatsPanel } from './chats-panel'
import { Rail } from './rail'
import { WorkspacePanel } from '../../workspace/panel'
import { Stage } from './stage'
import { WindowControls } from '../../ui/window-controls'
import { SetupLayer } from '../../onboarding/layer'
import { StatusBar } from './status-bar'
import { Commands } from '../../commands/commands'
import { ToastStack } from '../../notify/toast-stack'
import './portal-shell.css'

export const PortalShell = () => {
  const { t, chatsOpen, clock, bridge, route: location } = useServices()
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
            <div className="portal-frame">
              {chatsShown && <ChatsPanel now={clock()} />}
              {chatsShown && (
                <div
                  aria-label="Resize panes"
                  aria-orientation="vertical"
                  className="portal-pane-resize"
                  role="separator"
                  tabIndex={0}
                />
              )}
              <Stage />
              <WorkspacePanel />
            </div>
          )}
          <WindowControls bridge={bridge} t={t} />
          <div className="completion-host" ref={setCompletionHost} />
          <SetupLayer />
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
