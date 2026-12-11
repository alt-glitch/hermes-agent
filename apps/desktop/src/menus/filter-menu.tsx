/**
 * The chat list's Filters menu (main's `filter-menu.tsx`), for both shells: how the list is grouped
 * and ordered, which chats it shows, and the list-wide actions. Rows this app's data answers work
 * on `Services.sessionView`; the rest are drawn disabled as main draws a disabled row:
 * grouping other than by date, the inbox-style rows and unread/draft states (no per-chat read state
 * on the wire), pull requests and projects (no git or project data), and Mark all as read.
 */

import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { MessageKey } from '../i18n/types'
import { DEFAULT_VIEW, isCustomized, isOrdering, type Ordering, type RowState } from '../sessions/view'
import { Codicon } from '../ui/icon'
import { importProfileArchive } from '../profiles/import-archive'
import './menu.css'
import './filter-menu.css'

const ORDER_ROWS: readonly { readonly id: Ordering; readonly icon: string; readonly label: MessageKey }[] = [
  { id: 'updated', icon: 'clock', label: 'sidebar.filter.updated' },
  { id: 'created', icon: 'add', label: 'sidebar.filter.created' },
  { id: 'tokens', icon: 'symbol-numeric', label: 'sidebar.filter.tokens' },
  { id: 'cost', icon: 'credit-card', label: 'sidebar.filter.cost' },
]

/** Live states the list can narrow to; unread and draft wait on a per-chat read state. */
const STATUS_ROWS: readonly {
  readonly id: RowState | 'unread' | 'draft'
  readonly label: MessageKey
}[] = [
  { id: 'needs-input', label: 'sidebar.filter.needsInput' },
  { id: 'working', label: 'sidebar.filter.working' },
  { id: 'unread', label: 'sidebar.filter.unread' },
  { id: 'draft', label: 'sidebar.filter.draft' },
  { id: 'idle', label: 'sidebar.filter.idle' },
]

/** A choice that keeps the menu open, as main's do. */
const keepOpen = (event: Event): void => event.preventDefault()

const Check = ({ checked }: { readonly checked: boolean }) => (
  <span aria-hidden className="menu-checkbox" data-checked={checked}>
    {checked && <Codicon name="check" />}
  </span>
)

const Sub = ({
  label,
  children,
  value,
}: {
  readonly label: string
  readonly children: ReactNode
  readonly value?: string
}) => (
  <DropdownMenu.Sub>
    <DropdownMenu.SubTrigger className="menu-item">
      <span className="menu-label">{label}</span>
      {value !== undefined && <span className="menu-value">{value}</span>}
      <Codicon className="menu-more" name="chevron-right" />
    </DropdownMenu.SubTrigger>
    <DropdownMenu.Portal>
      <DropdownMenu.SubContent className="menu" collisionPadding={8} sideOffset={4}>
        {children}
      </DropdownMenu.SubContent>
    </DropdownMenu.Portal>
  </DropdownMenu.Sub>
)

export const FilterMenu = ({
  className,
  children,
}: {
  readonly className: string
  readonly children: ReactNode
}) => {
  const services = useServices()
  const { t, sessionView, navigate } = services
  const view = useStore(sessionView)
  const toggleStatus = (state: RowState): void =>
    sessionView.update(v => ({
      ...v,
      status: v.status.includes(state) ? v.status.filter(s => s !== state) : [...v.status, state],
    }))
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          aria-label={t.t('sidebar.filter.filters')}
          className={className}
          data-active={isCustomized(view) ? '' : undefined}
          type="button"
        >
          {children}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="start" className="menu filter-menu" collisionPadding={8} sideOffset={4}>
          <DropdownMenu.Group>
            <Sub label={t.t('sidebar.filter.grouping')} value={t.t('sidebar.filter.updated')}>
              <DropdownMenu.RadioGroup value="date">
                <DropdownMenu.RadioItem className="menu-item" onSelect={keepOpen} value="date">
                  <Codicon className="menu-icon" name="clock" />
                  <span className="menu-label">{t.t('sidebar.filter.updated')}</span>
                  <Check checked />
                </DropdownMenu.RadioItem>
                <DropdownMenu.RadioItem className="menu-item" disabled value="profile">
                  <Codicon className="menu-icon" name="account" />
                  <span className="menu-label">{t.t('sidebar.gatewayGroups.grouping')}</span>
                </DropdownMenu.RadioItem>
                <DropdownMenu.RadioItem className="menu-item" disabled value="project">
                  <Codicon className="menu-icon" name="root-folder" />
                  <span className="menu-label">{t.t('sidebar.filter.project')}</span>
                </DropdownMenu.RadioItem>
                <DropdownMenu.RadioItem className="menu-item" disabled value="status">
                  <Codicon className="menu-icon" name="pulse" />
                  <span className="menu-label">{t.t('sidebar.filter.status')}</span>
                </DropdownMenu.RadioItem>
              </DropdownMenu.RadioGroup>
            </Sub>
            <Sub label={t.t('sidebar.filter.ordering')}>
              <DropdownMenu.RadioGroup
                onValueChange={value => {
                  if (isOrdering(value)) sessionView.update(v => ({ ...v, ordering: value }))
                }}
                value={view.ordering}
              >
                {ORDER_ROWS.map(row => (
                  <DropdownMenu.RadioItem
                    className="menu-item"
                    key={row.id}
                    onSelect={keepOpen}
                    value={row.id}
                  >
                    <Codicon className="menu-icon" name={row.icon} />
                    <span className="menu-label">{t.t(row.label)}</span>
                    <Check checked={view.ordering === row.id} />
                  </DropdownMenu.RadioItem>
                ))}
              </DropdownMenu.RadioGroup>
            </Sub>
            <DropdownMenu.CheckboxItem checked={false} className="menu-item" disabled>
              <Codicon className="menu-icon" name="inbox" />
              <span className="menu-label">{t.t('sidebar.filter.inboxStyle')}</span>
              <Check checked={false} />
            </DropdownMenu.CheckboxItem>
          </DropdownMenu.Group>
          <DropdownMenu.Separator className="menu-separator" />
          <DropdownMenu.Group>
            <DropdownMenu.Label className="menu-heading">{t.t('sidebar.filter.filters')}</DropdownMenu.Label>
            <Sub label={t.t('sidebar.filter.status')}>
              {STATUS_ROWS.map(row => {
                const id = row.id
                const live = id === 'unread' || id === 'draft' ? null : id
                const checked = live !== null && view.status.includes(live)
                return (
                  <DropdownMenu.CheckboxItem
                    checked={checked}
                    className="menu-item"
                    disabled={live === null}
                    key={id}
                    onCheckedChange={() => {
                      if (live !== null) toggleStatus(live)
                    }}
                    onSelect={keepOpen}
                  >
                    <span aria-hidden className="filter-menu-dot" data-state={id} />
                    <span className="menu-label">{t.t(row.label)}</span>
                    <Check checked={checked} />
                  </DropdownMenu.CheckboxItem>
                )
              })}
            </Sub>
            <Sub label={t.t('sidebar.filter.profile')}>
              <DropdownMenu.Item
                className="menu-item"
                onSelect={() => navigate({ kind: 'page', page: 'profiles', query: {} })}
              >
                <span className="menu-label">{t.t('profiles.newProfile')}</span>
              </DropdownMenu.Item>
              <DropdownMenu.Item className="menu-item" onSelect={() => void importProfileArchive(services)}>
                <span className="menu-label">{t.t('profiles.importProfile')}</span>
              </DropdownMenu.Item>
            </Sub>
            <DropdownMenu.CheckboxItem
              checked={view.archived}
              className="menu-item"
              onCheckedChange={checked => sessionView.update(v => ({ ...v, archived: checked === true }))}
              onSelect={keepOpen}
            >
              <span aria-hidden className="menu-icon" />
              <span className="menu-label">{t.t('sidebar.filter.archived')}</span>
              <Check checked={view.archived} />
            </DropdownMenu.CheckboxItem>
            <DropdownMenu.CheckboxItem
              checked={view.hideMessaging}
              className="menu-item"
              onCheckedChange={checked =>
                sessionView.update(v => ({ ...v, hideMessaging: checked === true }))
              }
              onSelect={keepOpen}
            >
              <span aria-hidden className="menu-icon" />
              <span className="menu-label">{t.t('sidebar.filter.hideMessagingChats')}</span>
              <Check checked={view.hideMessaging} />
            </DropdownMenu.CheckboxItem>
            {isCustomized(view) && (
              <DropdownMenu.Item className="menu-item" onSelect={() => sessionView.set(DEFAULT_VIEW)}>
                <span className="menu-label">{t.t('sidebar.filter.resetToDefaults')}</span>
              </DropdownMenu.Item>
            )}
          </DropdownMenu.Group>
          <DropdownMenu.Separator className="menu-separator" />
          <DropdownMenu.Item className="menu-item" disabled>
            <span className="menu-label">{t.t('sidebar.markAllRead')}</span>
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
