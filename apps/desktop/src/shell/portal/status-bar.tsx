/** The portal shell's status bar along the bottom edge, and the window controls. */

import { useServices } from '../../app/services'
import { ApprovalMenu } from '../../menus/approval-menu'
import type { ReadStore } from '../../core/store'
import type { Transcript } from '../../transcript/types'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import './status-bar.css'

const APPROVAL_MODES: Readonly<Record<string, string>> = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
}

/**
 * The folder the open chat works in, as the workspace chip names it (its last path segment); null
 * when the chat has no folder, and the chip says Home (main `workspace-statusbar-item.tsx`).
 */
const useWorkspace = (): string | null => {
  const { route, backends, sessions, conversations } = useServices()
  const current = useStore(route)
  const profile = current.kind === 'session' ? (current.owner?.profile ?? backends.home()) : backends.home()
  const session = current.kind === 'session' ? current.session : null
  const live = session === null ? null : conversations.peek(profile, session)
  const header = useStore(live?.transcript ?? NO_TRANSCRIPT, t => t?.header?.cwd ?? null)
  const row = useStore(sessions(profile).state, state =>
    session === null ? null : (state.value?.sessions.find(s => s.id === session)?.cwd ?? null),
  )
  const cwd = session === null ? null : (header ?? row)
  return cwd === null || cwd === '' ? null : (cwd.split(/[\\/]/).findLast(Boolean) ?? null)
}

const NO_TRANSCRIPT: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

export const StatusBar = () => {
  const { t, config, bridge, statusBarOpen } = useServices()
  const open = useStore(statusBarOpen)
  const folder = useWorkspace()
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
        {/* Choosing the chat's folder waits on the projects surface: drawn disabled. */}
        <button className="portal-status-chip" disabled type="button">
          <Codicon name={folder === null ? 'home' : 'folder'} />
          {folder ?? t.t('sidebar.projects.home')}
        </button>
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
