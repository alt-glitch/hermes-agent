/** The portal shell's status bar along the bottom edge, and the window controls. */

import { useServices } from '../../app/services'
import { ApprovalMenu } from '../../menus/approval-menu'
import { FolderMenu } from '../../workspace/folder-menu'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import './status-bar.css'

const APPROVAL_MODES: Readonly<Record<string, string>> = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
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
      <div className="portal-status-item">
        <FolderMenu className="portal-status-chip" />
      </div>
      <div
        aria-label={t.t('shell.statusbar.toggleApprovalMode')}
        className="portal-status-item"
        role="button"
        tabIndex={-1}
      >
        <ApprovalMenu className="portal-status-chip" mode={mode}>
          <Codicon name="shield" />
          {t.t(modeKey as never)}
        </ApprovalMenu>
      </div>
      <span aria-live="polite" className="sr-only" role="status" />
      {/* Version & updates opens main's update panel, not built yet: drawn disabled. */}
      <button className="portal-status-chip portal-status-version" disabled type="button">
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
