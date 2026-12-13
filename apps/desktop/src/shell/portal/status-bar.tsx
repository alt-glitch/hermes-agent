/**
 * The portal shell's status bar (main `redesign/portal-status-bar.tsx`): the chat's readouts as
 * chips in the floor under the workspace frame, ending at the frame's end, with the toggle that
 * collapses them. Collapsed, the frame takes the floor back and the toggle floats in its corner.
 */

import { useEffect } from 'react'
import { createPortal } from 'react-dom'

import { useServices } from '../../app/services'
import { PluginStatus } from '../../plugins/surfaces'
import { ApprovalMenu } from '../../menus/approval-menu'
import { VersionButton } from '../../updates/updates'
import { FolderMenu } from '../../workspace/folder-menu'
import { useStore } from '../../core/react'
import { PixelIcon } from '../../ui/pixel-icon'
import { ContextMeter } from './context-meter'
import { STATUS_ACTION, StatusChip } from './status-chip'
import './status-bar.css'

const APPROVAL_MODES = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
} as const

const isApprovalMode = (value: string): value is keyof typeof APPROVAL_MODES => value in APPROVAL_MODES

/** The frame makes room for the open bar off this attribute (main: `data-portal-status-bar`). */
const OPEN_ATTRIBUTE = 'data-portal-status-bar'

export const StatusBar = () => {
  const { t, config, statusBarOpen } = useServices()
  const open = useStore(statusBarOpen)
  const mode = useStore(config.state, state => {
    const value = state.value?.values['approvals.mode']
    return typeof value === 'string' ? value : 'smart'
  })
  const modeKey = isApprovalMode(mode) ? APPROVAL_MODES[mode] : APPROVAL_MODES.smart
  const label = open ? t.t('features.portalStatusBar.collapse') : t.t('features.portalStatusBar.open')
  useEffect(() => {
    const root = document.documentElement
    root.toggleAttribute(OPEN_ATTRIBUTE, open)
    return () => root.removeAttribute(OPEN_ATTRIBUTE)
  }, [open])
  // Portalled to the body, as main mounts it: it stands in the canvas under the frame on every page.
  return createPortal(
    <div data-open={open || undefined} data-slot="portal-status-bar">
      {open && (
        <div data-slot="portal-status-bar-items">
          <StatusChip item="workspace-cwd" label={t.t('shell.statusbar.toggleWorkspace')}>
            <FolderMenu className={STATUS_ACTION} />
          </StatusChip>
          <ContextMeter />
          <StatusChip item="approval-mode" label={t.t('shell.statusbar.toggleApprovalMode')}>
            <ApprovalMenu className={STATUS_ACTION} mode={mode}>
              <PixelIcon className="size-3.5 opacity-70" name="shield" />
              <span className="truncate">{t.t(modeKey)}</span>
            </ApprovalMenu>
          </StatusChip>
          <span aria-live="polite" className="sr-only" role="status" />
          <PluginStatus />
          <StatusChip item="version-client">
            <VersionButton className={STATUS_ACTION} />
          </StatusChip>
        </div>
      )}
      <button
        aria-expanded={open}
        aria-label={label}
        data-slot="portal-status-bar-toggle"
        onClick={() => statusBarOpen.set(!open)}
        type="button"
      >
        <span aria-hidden />
      </button>
    </div>,
    document.body,
  )
}
