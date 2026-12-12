/** The window's root: for the app window, the shell the user chose around the route's page. */

import { TerminalDock } from '../workspace/terminal-dock'
import { InboxProvider } from '../inbox/context'
import { HudHandoff } from '../hud/handoff'
import { HudWindow } from '../hud/hud-window'
import { QuickEntryRelay } from './relays'
import { DeepLinkRelay } from './deep-link-relay'
import { PluginRuntime } from '../plugins/surfaces'
import { useServices } from './services'
import { useStore } from '../core/react'
import { ClassicShell } from '../shell/classic/classic-shell'
import { PortalShell } from '../shell/portal/portal-shell'
import { BrowserWindow } from '../windows/browser'
import { PetCompanion, PetWindow } from '../windows/pet'
import { QuickEntry } from '../windows/quick-entry'
import { WakeCue } from '../windows/wake'

const MainWindow = () => {
  const { look, bridge } = useServices()
  const shell = useStore(look, value => value.shell)
  return (
    <>
      {bridge.boot.window.kind === 'main' && <QuickEntryRelay />}
      {bridge.boot.window.kind === 'main' && <DeepLinkRelay />}
      <PluginRuntime />
      {bridge.boot.window.kind === 'main' && <HudHandoff />}
      {bridge.boot.window.kind === 'main' && <PetCompanion />}
      {shell === 'portal' ? <PortalShell /> : <ClassicShell />}
      <TerminalDock />
    </>
  )
}

/** What each kind of window shows; main decides the kind before the first paint. */
export const App = () => {
  const { bridge } = useServices()
  switch (bridge.boot.window.kind) {
    case 'wake':
      return <WakeCue />
    case 'pet':
      return <PetWindow />
    case 'quick-entry':
      return <QuickEntry />
    case 'browser':
      return <BrowserWindow />
    case 'hud':
      return (
        <InboxProvider>
          <HudWindow />
        </InboxProvider>
      )
    default:
      return (
        <InboxProvider>
          <MainWindow />
        </InboxProvider>
      )
  }
}
