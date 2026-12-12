/** The portal shell: rail, chat list, stage, status bar, window controls. */

import { useLayoutEffect, useState } from 'react'
import { windowSize } from '../../panes/navigation'
import { NavigationSheet, NavToggle } from './navigation-sheet'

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
import { useGuidance } from '../../settings/guidance'
import { SetupLayer } from '../../onboarding/layer'
import { StatusBar } from './status-bar'
import { Commands } from '../../commands/commands'
import { ToastStack } from '../../notify/toast-stack'
import './portal-shell.css'

const MainSetup = () => {
  useGuidance()
  return <SetupLayer />
}

export const PortalShell = () => {
  const { t, chatsOpen, clock, bridge, route: location, workspace } = useServices()
  const detached = bridge.boot.window.kind === 'session'
  const flipped = useStore(workspace.layout.flipped)
  const viewport = workspace.layout.viewport
  const size = useStore(viewport)
  const docked = useStore(chatsOpen) && !detached && size === 'wide'
  useLayoutEffect(() => {
    const measure = () => viewport.set(windowSize(window.innerWidth))
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [viewport])
  const route = useStore(location)
  const overlay = route.kind === 'page' && OVERLAY_PAGES.has(route.page) ? route : null
  const [completionHost, setCompletionHost] = useState<HTMLElement | null>(null)
  return (
    <Commands>
      <CompletionHost.Provider value={completionHost}>
        <div className="portal-shell" data-shell="portal">
          {!detached && size !== 'compact' && <Rail />}
          {!detached && size === 'compact' && overlay && <NavToggle compact />}
          {!detached && size !== 'wide' && <NavigationSheet compact={size === 'compact'} />}
          {overlay === null && (
            <div className="portal-frame" data-flipped={flipped}>
              {docked && (
                <ResizePane side="chat">
                  <ChatsPanel now={clock()} />
                </ResizePane>
              )}
              <Stage />
              <WorkspacePanel />
            </div>
          )}
          <WindowControls bridge={bridge} t={t} />
          <div className="completion-host" ref={setCompletionHost} />
          {!detached && <MainSetup />}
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
