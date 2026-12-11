/** The portal shell's status bar along the bottom edge, and the window controls. */

import { useServices } from '../../app/services'
import { ApprovalMenu } from '../../menus/approval-menu'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import { VersionButton } from '../updates-dialog'
import { useWorkspace, useWorkspaceLabel, WorkspaceMenu } from '../workspace-menu'
import './status-bar.css'

const APPROVAL_MODES: Readonly<Record<string, string>> = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
}

export const StatusBar = () => {
  const { t, config, bridge, statusBarOpen } = useServices()
  const open = useStore(statusBarOpen)
  const { workspace, draft } = useWorkspace()
  const label = useWorkspaceLabel(workspace)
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
        <WorkspaceMenu className="portal-status-chip" draft={draft} workspace={workspace}>
          <Codicon name={workspace.kind === 'home' ? 'home' : 'folder'} />
          {label}
        </WorkspaceMenu>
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
      <VersionButton className="portal-status-chip portal-status-version">
        <Codicon name="tag" />
        {`v${bridge.boot.version}`}
      </VersionButton>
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
