/**
 * What the window-control buttons do, and the state they draw from (main window-controls.ts).
 *
 * Windows and Linux windows carry no caption buttons: the page draws minimize, maximize/restore and
 * close and sends their action here. Maximize toggles, and afterwards the window takes the keyboard
 * focus again: under WSLg's RAIL host a maximize or restore from a page-drawn button keeps the
 * pointer but drops the keyboard, so typing and Ctrl+V went nowhere until a restart (main
 * 8ffc2f0369, #113247).
 */

import type { WindowState } from '@hermes/desktop-ipc'

/** The part of Electron's BrowserWindow the buttons use. */
export interface Controllable {
  minimize(): void
  maximize(): void
  unmaximize(): void
  isMaximized(): boolean
  setFullScreen(on: boolean): void
  isFullScreen(): boolean
  isFocused(): boolean
  focus(): void
  close(): void
}

export type WindowAction = 'minimize' | 'maximize' | 'unmaximize' | 'toggleMaximize' | 'close' | 'fullscreen'

export function controlWindow(window: Controllable, action: WindowAction): void {
  switch (action) {
    case 'minimize':
      return window.minimize()
    case 'close':
      return window.close()
    case 'fullscreen':
      return window.setFullScreen(!window.isFullScreen())
    case 'maximize':
    case 'unmaximize':
    case 'toggleMaximize': {
      const maximize = action === 'toggleMaximize' ? !window.isMaximized() : action === 'maximize'
      if (maximize) window.maximize()
      else window.unmaximize()
      window.focus()
      return
    }
  }
}

export const windowState = (window: Controllable): WindowState => ({
  focused: window.isFocused(),
  maximized: window.isMaximized(),
  fullscreen: window.isFullScreen(),
})
