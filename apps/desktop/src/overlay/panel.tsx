/**
 * The pieces an overlay page is built from (main `app/overlays/panel.tsx`, its redesign branches):
 * the page header (a display H1, its description, actions at its end), a master list (search field,
 * rows with a kebab menu, a quiet "+" at the end) beside a detail column, and empty states as cards.
 */

import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'

import { MenuEntries, MenuSurface, type MenuEntry } from '../menus/menu'
import { EmptyState } from '../ui/empty-state'
import { Codicon } from '../ui/icon'
import { PageHeader } from '../ui/page/page-header'
import './panel.css'

export { EmptyState, PageHeader }

/** A panel's heading: the page header, a quiet count or status at its end before the actions. */
export const PanelHeader = ({
  title,
  subtitle,
  meta,
  actions,
}: {
  readonly title: ReactNode
  readonly subtitle?: ReactNode
  /** A quiet count or status at the heading row's end ("3 schedules"), never under the H1. */
  readonly meta?: ReactNode
  readonly actions?: ReactNode
}) => (
  <PageHeader
    actions={
      (meta !== undefined || actions !== undefined) && (
        <>
          {meta !== undefined && <span className="panel-header-meta">{meta}</span>}
          {actions}
        </>
      )
    }
    description={subtitle}
    title={title}
  />
)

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

/** "Nothing here": the redesign's one empty card, at the top of the content. */
export const PanelEmpty = ({
  title,
  description,
  action,
}: {
  readonly title?: ReactNode
  readonly description?: ReactNode
  readonly action?: ReactNode
}) => (
  <div className="panel-empty">
    <EmptyState action={action} description={description} title={title} />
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
