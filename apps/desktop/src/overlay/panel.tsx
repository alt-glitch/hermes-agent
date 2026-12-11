/**
 * The pieces an overlay page is built from, drawn per shell as main draws them. Classic: a small
 * heading with a count, a master list (search field, rows with a kebab menu, a quiet "+" at the
 * end) beside a detail column. Portal: the page header (a display H1, its description, actions at
 * its end) and empty states as cards.
 */

import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { MenuEntries, MenuSurface, type MenuEntry } from '../menus/menu'
import { Codicon } from '../ui/icon'
import './panel.css'

const useShell = () => {
  const { look } = useServices()
  return useStore(look, value => value.shell)
}

/** The portal page's header: H1, one line of description, controls at the H1 row's end. */
export const PageHeader = ({
  title,
  description,
  actions,
}: {
  readonly title: ReactNode
  readonly description?: ReactNode
  readonly actions?: ReactNode
}) => (
  <header className="page-header">
    <h1>{title}</h1>
    {description !== undefined && <div className="page-header-description">{description}</div>}
    {actions !== undefined && <div className="page-header-actions">{actions}</div>}
  </header>
)

/**
 * A panel's heading. Classic: the small title and its subtitle (a count), or nothing when the
 * classic page shows only its empty state; portal: the page header.
 */
export const PanelHeader = ({
  title,
  subtitle,
  portalTitle,
  hideInClassic = false,
  actions,
}: {
  readonly title: ReactNode
  readonly subtitle?: ReactNode
  /** The portal page's own name where it differs from classic's count title. */
  readonly portalTitle?: ReactNode
  readonly hideInClassic?: boolean
  readonly actions?: ReactNode
}) => {
  const shell = useShell()
  if (shell === 'portal')
    return <PageHeader actions={actions} description={subtitle} title={portalTitle ?? title} />
  if (hideInClassic) return null
  return (
    <header className="panel-header" data-actions={actions !== undefined}>
      <div className="panel-header-titles">
        <h2>{title}</h2>
        {subtitle !== undefined && <p>{subtitle}</p>}
      </div>
      {actions !== undefined && <div className="panel-header-actions">{actions}</div>}
    </header>
  )
}

/** Master list beside detail. */
export const PanelBody = ({ children }: { readonly children: ReactNode }) => (
  <div className="panel-body">{children}</div>
)

export const SearchField = ({
  label,
  value,
  onChange,
}: {
  readonly label: string
  readonly value: string
  readonly onChange: (value: string) => void
}) => (
  <div className="panel-search" data-filled={value !== ''}>
    <svg aria-hidden={false} fill="none" height="14" role="img" viewBox="0 0 24 24" width="14">
      <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
      <path d="m20 20-3.5-3.5" stroke="currentColor" strokeLinecap="round" strokeWidth="2" />
    </svg>
    <input
      aria-label={label}
      onChange={event => onChange(event.currentTarget.value)}
      placeholder={label}
      type="text"
      value={value}
    />
  </div>
)

/** The left master column: a pinned search field over the scrolling rows. */
export const PanelList = ({
  search,
  children,
}: {
  readonly search?: {
    readonly label: string
    readonly value: string
    readonly onChange: (value: string) => void
  }
  readonly children: ReactNode
}) => (
  <div className="panel-list">
    {search !== undefined && (
      <SearchField label={search.label} onChange={search.onChange} value={search.value} />
    )}
    <div className="panel-list-rows">{children}</div>
  </div>
)

/** One row of the master list: the row selects, its kebab opens the row's actions. */
export const PanelListRow = ({
  active,
  title,
  lead,
  meta,
  menuLabel,
  menu,
  onSelect,
}: {
  readonly active: boolean
  readonly title: string
  readonly lead?: ReactNode
  readonly meta?: ReactNode
  readonly menuLabel?: string
  readonly menu?: readonly MenuEntry[]
  readonly onSelect: () => void
}) => (
  <div className="panel-row" data-active={active}>
    <button aria-current={active || undefined} className="panel-row-select" onClick={onSelect} type="button">
      {lead}
      <span className="panel-row-title">{title}</span>
    </button>
    {meta !== undefined && <span className="panel-row-meta">{meta}</span>}
    {menu !== undefined && menu.length > 0 && (
      <div className="panel-row-menu">
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button aria-label={menuLabel ?? title} className="panel-row-kebab" type="button">
              <Codicon name="kebab-vertical" />
            </button>
          </DropdownMenu.Trigger>
          <MenuSurface align="end" className="panel-row-menu-surface">
            <MenuEntries entries={menu} />
          </MenuSurface>
        </DropdownMenu.Root>
      </div>
    )}
  </div>
)

/** The quiet centred "+" at the end of a master list; its label is its name only. */
export const PanelAddButton = ({
  label,
  onClick,
}: {
  readonly label: string
  readonly onClick: () => void
}) => (
  <button aria-label={label} className="panel-add" onClick={onClick} title={label} type="button">
    <Codicon name="add" />
  </button>
)

/** The scrolling detail column. */
export const PanelDetail = ({ children }: { readonly children: ReactNode }) => (
  <div className="panel-detail">
    <div className="panel-detail-inner">{children}</div>
  </div>
)

/** "Nothing here": classic centres an icon, a title and a line of help; portal draws a card. */
export const PanelEmpty = ({
  icon,
  title,
  description,
  action,
}: {
  readonly icon: string
  readonly title?: ReactNode
  readonly description?: ReactNode
  readonly action?: ReactNode
}) => {
  const shell = useShell()
  if (shell === 'portal')
    return (
      <div className="panel-empty-card">
        <EmptyState action={action} description={description} title={title} />
      </div>
    )
  return (
    <div className="panel-empty">
      <div className="panel-empty-inner">
        <Codicon className="panel-empty-icon" name={icon} />
        {title !== undefined && <p className="panel-empty-title">{title}</p>}
        {description !== undefined && <p className="panel-empty-description">{description}</p>}
        {action !== undefined && <div className="panel-empty-action">{action}</div>}
      </div>
    </div>
  )
}

/** The portal's one empty state: title, one line of help, one labelled action. */
export const EmptyState = ({
  title,
  description,
  action,
}: {
  readonly title?: ReactNode
  readonly description?: ReactNode
  readonly action?: ReactNode
}) => (
  <div className="empty-state">
    <div>
      {title !== undefined && <div className="empty-state-title">{title}</div>}
      {description !== undefined && <div className="empty-state-description">{description}</div>}
      {action !== undefined && <div className="empty-state-action">{action}</div>}
    </div>
  </div>
)

export const PanelSectionLabel = ({ children }: { readonly children: ReactNode }) => (
  <div className="panel-section-label">{children}</div>
)

/** An inspector-style key/value list. */
export const PanelMeta = ({
  rows,
}: {
  readonly rows: readonly { readonly label: string; readonly value: ReactNode }[]
}) => (
  <dl className="panel-meta">
    {rows.map(row => (
      <div className="panel-meta-row" key={row.label}>
        <dt>{row.label}</dt>
        <dd>{row.value}</dd>
      </div>
    ))}
  </dl>
)

export type PillTone = 'bad' | 'good' | 'muted' | 'warn'

export const PanelPill = ({
  tone = 'muted',
  children,
}: {
  readonly tone?: PillTone
  readonly children: ReactNode
}) => (
  <span className="panel-pill" data-tone={tone}>
    {children}
  </span>
)

/** A detail header's visible action (pause, run now); `primary` fills it. */
export const PanelAction = ({
  icon,
  children,
  disabled = false,
  primary = false,
  onClick,
}: {
  readonly icon: string
  readonly children: ReactNode
  readonly disabled?: boolean
  readonly primary?: boolean
  readonly onClick: () => void
}) => (
  <button className="panel-action" data-primary={primary} disabled={disabled} onClick={onClick} type="button">
    <Codicon name={icon} />
    {children}
  </button>
)

/** What the page's last write came to, in main's words, until the next one. */
export const Outcome = ({ outcome }: { readonly outcome: PageOutcome | null }) =>
  outcome === null ? null : (
    <div className="panel-outcome" data-tone={outcome.tone} role="status">
      <span className="panel-outcome-title">{outcome.title}</span>
      {outcome.detail !== '' && <span className="panel-outcome-detail">{outcome.detail}</span>}
    </div>
  )

export interface PageOutcome {
  readonly tone: 'success' | 'error'
  readonly title: string
  readonly detail: string
}
