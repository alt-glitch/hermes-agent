/** The portal shell: rail, chat list, stage, status bar, window controls. */

import { useLayoutEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { windowSize } from '../../panes/navigation'
import { NavigationSheet, NavToggle } from './navigation-sheet'

import { hasPageView, PageHost } from '../../app/pages'
import { CompletionHost } from '../../composer/completion'
import { OVERLAY_PAGES, placementOf, type Route } from '../../app/routes'
import { PluginPage } from '../../plugins/surfaces'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { GatewayRestartDialog } from '../../gateways/restart-dialog'
import { ChatsPanel } from './chats-panel'
import { Rail } from './rail'
import { ResizePane, LayoutControls } from '../../panes/layout-controls'
import { TourHost } from '../../workspace/tour-host'
import { WorkspacePanel } from '../../workspace/panel'
import { Stage } from './stage'
import { WindowControls } from '../../ui/window-controls'
import { SetupLayer } from '../../onboarding/layer'
import { SplashLayer } from '../../onboarding/splash-layer'
import { StatusBar } from './status-bar'
import { Commands } from '../../commands/commands'
import { HistoryReminder } from '../../notify/history-reminder'
import { ToastStack } from '../../notify/toast-stack'
import './portal-shell.css'

/** Whether a route fills the frame beside the rail on its own (no Chats panel, no tab strip). */
const framed = (route: Route): boolean =>
  route.kind === 'extension' ||
  (route.kind === 'page' && placementOf(route.page) === 'frame' && hasPageView(route.page))

/** A page that fills the frame: main draws every non-chat page across the whole workspace. */
const FramePage = ({ route }: { readonly route: Route }) => (
  <div className="portal-frame-page" data-find-surface="">
    {route.kind === 'extension' ? (
      <PluginPage path={route.path} />
    ) : route.kind === 'page' ? (
      <PageHost route={route} />
    ) : null}
  </div>
)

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
  const page = framed(route)
  const [completionHost, setCompletionHost] = useState<HTMLElement | null>(null)
  return (
    <Commands>
      <CompletionHost.Provider value={completionHost}>
        <div className="portal-shell" data-shell="portal">
          {!detached && size !== 'compact' && <Rail />}
          {!detached && size === 'compact' && (overlay || page) && <NavToggle compact />}
          {!detached && size !== 'wide' && <NavigationSheet compact={size === 'compact'} />}
          {overlay === null && (
            <div className="portal-frame" data-flipped={flipped}>
              {page && !detached ? (
                <FramePage route={route} />
              ) : (
                <>
                  {docked && (
                    <ResizePane side="chat">
                      <ChatsPanel now={clock()} />
                    </ResizePane>
                  )}
                  <Stage />
                  <WorkspacePanel />
                </>
              )}
            </div>
          )}
          <WindowControls bridge={bridge} t={t} />
          <div className="completion-host" ref={setCompletionHost} />
          {!detached && <SetupLayer />}
          {!detached && <SplashLayer />}
          {!detached && <TourHost />}
          {!detached && <HistoryReminder />}
          <LayoutControls />
          <GatewayRestartDialog />
          {overlay !== null && <PageHost route={overlay} />}
          <StatusBar />
          {createPortal(
            <section aria-label={t.t('notifications.region')} className="portal-toasts">
              <ToastStack where={null} />
            </section>,
            document.body,
          )}
        </div>
      </CompletionHost.Provider>
    </Commands>
  )
}
