/** Minimize, maximize and close, drawn by the app on Windows and Linux (macOS keeps its own). */

import type { Bridge, WindowState } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'

import type { Translator } from '../i18n/load'
import { Codicon } from './icon'
import './window-controls.css'

type Action = 'minimize' | 'toggleMaximize' | 'close'

/** Whether the window is maximized or full screen now, and as it changes (main's window-state push). */
const useWindowState = (bridge: Bridge): WindowState | null => {
  const [state, setState] = useState<WindowState | null>(null)
  useEffect(() => {
    let live = true
    const off = bridge.on('window.changed', next => setState(next))
    const first = async (): Promise<void> => {
      const now = await bridge.invoke('window.state')
      if (live) setState(current => current ?? now)
    }
    void first()
    return () => {
      live = false
      off()
    }
  }, [bridge])
  return state
}

export const WindowControls = ({ bridge, t }: { readonly bridge: Bridge; readonly t: Translator }) => {
  const state = useWindowState(bridge)
  // A full-screen window has no caption buttons (main hides them).
  if (bridge.boot.titleBar === 'native' || state?.fullscreen === true) return null
  const maximized = state?.maximized === true
  const control = (action: Action) => () => bridge.send('window.control', { action })
  return (
    <div aria-label={t.t('shell.windowControls')} className="window-controls" role="group">
      <button aria-label="Minimize window" onClick={control('minimize')} type="button">
        <Codicon className="window-controls-12" name="chrome-minimize" />
      </button>
      <button
        aria-label={maximized ? 'Restore window' : 'Maximize window'}
        onClick={control('toggleMaximize')}
        type="button"
      >
        <Codicon className="window-controls-10" name={maximized ? 'chrome-restore' : 'chrome-maximize'} />
      </button>
      <button aria-label="Close window" onClick={control('close')} type="button">
        <Codicon className="window-controls-12" name="chrome-close" />
      </button>
    </div>
  )
}
