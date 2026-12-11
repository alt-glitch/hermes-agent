/** The panes area's window services: the right sidebar and its terminals, built for `app/areas.ts`. */

import { field } from '@hermes/wire'

import type { AreaDeps } from '../app/areas'
import type { ReadStore } from '../core/store'
import { createPanes, type Panes } from './panes'
import type { PaneScreen, ScreenLook } from './screen'
import { terminalPort } from './terminals'
import { yieldsToApp } from './yields'

export type PanesArea = Panes<PaneScreen>

export const createPanesArea = ({ window, app, backends, config, sessions, toasts }: AreaDeps): PanesArea => {
  const bridge = app.bridge
  // The terminal's look: the window's light or dark, and `terminal.font_family` from config.yaml.
  const screenLook = (): ScreenLook => {
    const family = field(config.state.get().value?.values['terminal'], 'font_family')
    return { dark: window.look.get().theme === 'dark', fontFamily: typeof family === 'string' ? family : '' }
  }
  const look: ReadStore<ScreenLook> = {
    get: screenLook,
    subscribe: listener => {
      const stops = [window.look.subscribe(listener), config.state.subscribe(listener)]
      return () => stops.forEach(stop => stop())
    },
  }
  return createPanes<PaneScreen>({
    port: terminalPort(bridge),
    // The one seam to xterm.js: loaded when the first terminal opens, not with the window.
    makeScreen: async () => {
      const { createScreen } = await import('./xterm-screen')
      const options = {
        look,
        platform: bridge.boot.platform,
        openLink: (url: string) => void bridge.invoke('shell.openExternal', { url }),
        readClipboard: () => bridge.invoke('clipboard.readText'),
        writeClipboard: (text: string) => bridge.send('clipboard.writeText', { text }),
        yields: (event: KeyboardEvent) => yieldsToApp(event, bridge.boot.platform, window.prefs.get()),
      }
      return () => createScreen(options)
    },
    // The open chat's folder; none: main's default project directory, else home.
    cwd: () => {
      const route = window.route.get()
      if (route.kind !== 'session') return null
      const profile = route.owner?.profile ?? backends.home()
      const row = sessions(profile)
        .state.get()
        .value?.sessions.find(s => s.id === route.session)
      return row?.cwd === undefined || row.cwd === null || row.cwd === '' ? null : row.cwd
    },
    failed: reason =>
      toasts.show({ kind: 'error', title: window.t.t('rightSidebar.terminal'), message: reason }),
  })
}
