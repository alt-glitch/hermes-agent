/** The portal shell's status bar along the bottom edge, and the window controls. */

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import './status-bar.css'

const APPROVAL_MODES: Readonly<Record<string, string>> = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
}

export const WindowControls = () => {
  const { t, bridge } = useServices()
  const control = (action: 'minimize' | 'maximize' | 'close') => () =>
    bridge.send('window.control', { action } as never)
  return (
    <div aria-label={t.t('shell.windowControls')} className="window-controls" role="group">
      <button aria-label="Minimize window" onClick={control('minimize')} type="button">
        <Codicon name="chrome-minimize" />
      </button>
      <button aria-label="Maximize window" onClick={control('maximize')} type="button">
        <Codicon name="chrome-maximize" />
      </button>
      <button aria-label="Close window" onClick={control('close')} type="button">
        <Codicon name="chrome-close" />
      </button>
    </div>
  )
}

export const StatusBar = () => {
  const { t, config, bridge, statusBarOpen } = useServices()
  const open = useStore(statusBarOpen)
  const mode = useStore(config.state, state => {
    const value = state.value?.values['approvals.mode']
    return typeof value === 'string' ? value : 'smart'
  })
  const modeKey = APPROVAL_MODES[mode] ?? 'shell.approvalMode.smart'
  return (
    <div className="portal-status-bar">
      <div
        aria-label={t.t('shell.statusbar.toggleWorkspace')}
        className="portal-status-item"
        role="button"
        tabIndex={-1}
      >
        <button className="portal-status-chip" type="button">
          <Codicon name="home" />
          {t.t('sidebar.projects.home')}
        </button>
      </div>
      <div
        aria-label={t.t('shell.statusbar.toggleApprovalMode')}
        className="portal-status-item"
        role="button"
        tabIndex={-1}
      >
        <button className="portal-status-chip" type="button">
          <Codicon name="shield" />
          {t.t(modeKey as never)}
        </button>
      </div>
      <span className="sr-only" role="status" />
      <button className="portal-status-chip portal-status-version" type="button">
        <Codicon name="tag" />
        {`v${bridge.boot.version}`}
      </button>
      <button
        aria-expanded={open}
        aria-label={open ? t.t('features.portalStatusBar.collapse') : t.t('features.portalStatusBar.open')}
        className="portal-status-toggle"
        onClick={() => statusBarOpen.set(!open)}
        type="button"
      >
        <Codicon name="layout-panel" />
      </button>
    </div>
  )
}
