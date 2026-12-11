/**
 * The right sidebar (main's `RightSidebarPane` frame): today it holds the terminal pane; the
 * files, review and preview panes join it as they are built. Drawn only while shown; the
 * terminals behind it live on in their store while it is hidden.
 */

import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { TerminalPane } from './terminal-pane'
import './right-sidebar.css'

export const RightSidebar = () => {
  const { t, areas } = useServices()
  const panes = areas.panes
  const shown = useStore(panes.sidebar)
  if (!shown) return null
  return (
    <aside
      aria-label={t.t('rightSidebar.aria')}
      className="right-sidebar relative flex h-full w-95 min-w-0 shrink-0 flex-col overflow-hidden border-l border-(--ui-stroke-secondary) bg-(--ui-sidebar-surface-background) text-(--ui-text-tertiary)"
      data-slot="right-sidebar"
    >
      <TerminalPane />
    </aside>
  )
}

/** The titlebar's "Show right sidebar" button. */
export const RightSidebarToggle = ({ className }: { readonly className: string }) => {
  const { t, areas } = useServices()
  const panes = areas.panes
  const shown = useStore(panes.sidebar)
  return (
    <button
      aria-label={shown ? t.t('titlebar.hideRightSidebar') : t.t('titlebar.showRightSidebar')}
      className={className}
      onClick={() => panes.toggle()}
      type="button"
    >
      <Codicon name="layout-sidebar-right" />
    </button>
  )
}

/** The status bar's terminal item: shows or hides the terminal (main's `terminal` status item). */
export const TerminalStatusItem = ({
  className,
  children,
}: {
  readonly className: string
  readonly children: ReactNode
}) => {
  const { t, areas } = useServices()
  const panes = areas.panes
  const shown = useStore(panes.sidebar)
  return (
    <button
      aria-pressed={shown}
      className={className}
      onClick={() => panes.toggle()}
      title={shown ? t.t('shell.statusbar.hideTerminal') : t.t('shell.statusbar.showTerminal')}
      type="button"
    >
      {children}
    </button>
  )
}
