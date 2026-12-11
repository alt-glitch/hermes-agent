/** Minimize, maximize and close, drawn by the app on Windows and Linux (macOS keeps its own). */

import type { Bridge } from '@hermes/desktop-ipc'

import type { Translator } from '../i18n/load'
import { Codicon } from './icon'
import './window-controls.css'

type Action = 'minimize' | 'maximize' | 'close'

export const WindowControls = ({ bridge, t }: { readonly bridge: Bridge; readonly t: Translator }) => {
  if (bridge.boot.titleBar === 'native') return null
  const control = (action: Action) => () => bridge.send('window.control', { action } as never)
  return (
    <div aria-label={t.t('shell.windowControls')} className="window-controls" role="group">
      <button aria-label="Minimize window" onClick={control('minimize')} type="button">
        <Codicon className="window-controls-12" name="chrome-minimize" />
      </button>
      <button aria-label="Maximize window" onClick={control('maximize')} type="button">
        <Codicon className="window-controls-10" name="chrome-maximize" />
      </button>
      <button aria-label="Close window" onClick={control('close')} type="button">
        <Codicon className="window-controls-12" name="chrome-close" />
      </button>
    </div>
  )
}
