/** Each window has one root. Portal owns navigation in the main window. */

import { TerminalDock } from '../workspace/terminal-dock'
import { ActivityNotifications } from '../bots/activity-notifications'
import { BotRelayRunner } from '../bots/relay-host'
import { InboxProvider } from '../inbox/context'
import { HudHandoff } from '../hud/handoff'
import { HudWindow } from '../hud/hud-window'
import { QuickEntryRelay } from './relays'
import { DeepLinkRelay } from './deep-link-relay'
import { PluginRuntime } from '../plugins/surfaces'
import { useServices } from './services'
import { PortalShell } from '../shell/portal/portal-shell'
import { BrowserWindow } from '../windows/browser'
import { PetCompanion, PetWindow } from '../windows/pet'
import { QuickEntry } from '../windows/quick-entry'
import { WakeCue } from '../windows/wake'
import { TelemetryHost } from '../telemetry/host'

const MainWindow = () => {
  const { bridge } = useServices()
  return (
    <>
      {bridge.boot.window.kind === 'main' && <QuickEntryRelay />}
      {bridge.boot.window.kind === 'main' && <ActivityNotifications />}
      {bridge.boot.window.kind === 'main' && <BotRelayRunner />}
      {bridge.boot.window.kind === 'main' && <DeepLinkRelay />}
      {bridge.boot.window.kind === 'main' && <TelemetryHost />}
      <PluginRuntime />
      {bridge.boot.window.kind === 'main' && <HudHandoff />}
      {bridge.boot.window.kind === 'main' && <PetCompanion />}
      <PortalShell />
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
