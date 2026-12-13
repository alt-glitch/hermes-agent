/** Shared chat filters and actions. Checks keep the menu open while the list updates. */
import type { ReactNode } from 'react'

import { useSources } from '../messaging/source-directory'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { MessageKey } from '../i18n/types'
import { DEFAULT_VIEW, isCustomized, isOrdering, type Ordering, type RowState } from '../sessions/view'
import { profileLabel } from '../profiles/label'
import { cn } from '../ui/cn'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu'
import { Codicon } from '../ui/icon'
import './menu.css'
import './filter-menu.css'

const ORDER_ROWS: readonly { readonly id: Ordering; readonly icon: string; readonly label: MessageKey }[] = [
  { id: 'updated', icon: 'clock', label: 'sidebar.filter.updated' },
  { id: 'created', icon: 'add', label: 'sidebar.filter.created' },
  { id: 'status', icon: 'pulse', label: 'sidebar.filter.status' },
  { id: 'tokens', icon: 'symbol-numeric', label: 'sidebar.filter.tokens' },
  { id: 'cost', icon: 'credit-card', label: 'sidebar.filter.cost' },
]

const STATUS_ROWS: readonly {
  readonly id: RowState
  readonly label: MessageKey
}[] = [
  { id: 'needs-input', label: 'sidebar.filter.needsInput' },
  { id: 'working', label: 'sidebar.filter.working' },
  { id: 'unread', label: 'sidebar.filter.unread' },
  { id: 'draft', label: 'sidebar.filter.draft' },
  { id: 'idle', label: 'sidebar.filter.idle' },
]

/** Keep the reason chats disappeared visible, even if every row is filtered out.
 * Clearing these filters leaves custom row styles, grouping and drag order alone. */
export const ActiveFilters = () => {
  const { t, sessionView, profiles: roster } = useServices()
  const available = useStore(roster.state, state => state.value?.profiles)
  const { status, ordering, archived, hideMessaging, profiles } = useStore(sessionView)
  const labels = []
  if (archived) labels.push(t.t('sidebar.filter.archived'))
  if (hideMessaging) labels.push(t.t('sidebar.filter.messagingChatsHidden'))
  for (const row of STATUS_ROWS) if (status.includes(row.id)) labels.push(t.t(row.label))
  const owners = available?.filter(profile => profiles.includes(profile.name))
  if (owners?.length) labels.push(owners.map(profileLabel).join(', '))
  const order = ORDER_ROWS.find(row => row.id === ordering)
  if (order && ordering !== DEFAULT_VIEW.ordering)
    labels.push(`${t.t('sidebar.filter.ordering')}: ${t.t(order.label)}`)
  if (!labels.length) return null
  return (
    <div className="portal-sidebar-filter-bar" role="status">
      <span>{labels.join(' · ')}</span>
      <button
        type="button"
        onClick={() =>
          sessionView.update(view => ({
            ...view,
            status: [],
            profiles: owners?.length ? [] : view.profiles,
            archived: false,
            hideMessaging: false,
            ordering: DEFAULT_VIEW.ordering,
          }))
        }
      >
        {t.t('sidebar.filter.resetToDefaults')}
      </button>
    </div>
  )
}

/** A choice that keeps the menu open, as main's do. */
const keepOpen = (event: Event): void => event.preventDefault()

/** The dot each live state paints (main `session-status-dot.tsx` DOT_VARIANTS); idle takes the
 * faintest grey, as main's filter hands it. */
const STATE_DOT: Readonly<Record<RowState, string>> = {
  'needs-input': 'size-1.5 rounded-full bg-ds-warning',
  working: 'size-1.5 rounded-full bg-(--ui-accent)',
  unread: 'size-1.5 rounded-full bg-(--ui-success)',
  draft: 'size-1.5 rounded-full border border-(--ui-text-quaternary)',
  idle: 'size-1.5 rounded-full bg-muted-foreground',
}

const ORDER_ICONS: Readonly<Record<Ordering, string>> = {
  updated: 'clock',
  created: 'add',
  status: 'pulse',
  tokens: 'symbol-numeric',
  cost: 'credit-card',
}

/**
 * The Chats panel's filter and sort menu (main `portal-filter-menu.tsx`): the ordering, the live
 * states shown, the archive, and whether chats from messaging platforms leave the list; Reset when
 * any differs from its default.
 */
export const FilterMenu = ({
  className,
  hasMessaging,
  hasCost = false,
  children,
}: {
  readonly className: string
  readonly hasMessaging: boolean
  /** Cost ordering is offered once any chat carries a cost (or it is already chosen). */
  readonly hasCost?: boolean
  readonly children: ReactNode
}) => {
  const sources = useSources()
  const { t, sessionView } = useServices()
  const view = useStore(sessionView)
  const customized = isCustomized(view)
  const orderings = ORDER_ROWS.filter(row => row.id !== 'cost' || hasCost || view.ordering === 'cost')
  return (
    <DropdownMenu
      onOpenChange={open => {
        if (open) sources.inspect()
      }}
    >
      <DropdownMenuTrigger asChild>
        <button
          aria-label={t.t('sidebar.filter.filters')}
          className={className}
          data-active={customized ? 'true' : undefined}
          data-slot="portal-sidebar-filter-toggle"
          type="button"
        >
          {children}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-52">
        <DropdownMenuGroup>
          <DropdownMenuLabel>{t.t('sidebar.filter.ordering')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            onValueChange={value => {
              if (isOrdering(value)) sessionView.update(v => ({ ...v, ordering: value }))
            }}
            value={view.ordering}
          >
            {orderings.map(row => (
              <DropdownMenuRadioItem key={row.id} onSelect={keepOpen} value={row.id}>
                <Codicon className="text-muted-foreground" name={ORDER_ICONS[row.id]} size="0.8125rem" />
                {t.t(row.label)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>{t.t('sidebar.filter.status')}</DropdownMenuLabel>
          {STATUS_ROWS.map(row => (
            <DropdownMenuCheckboxItem
              checked={view.status.includes(row.id)}
              key={row.id}
              onSelect={event => {
                keepOpen(event)
                sessionView.update(v => ({
                  ...v,
                  status: v.status.includes(row.id)
                    ? v.status.filter(s => s !== row.id)
                    : [...v.status, row.id],
                }))
              }}
            >
              <span aria-hidden className={cn('shrink-0', STATE_DOT[row.id])} />
              {t.t(row.label)}
            </DropdownMenuCheckboxItem>
          ))}
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuCheckboxItem
            checked={view.archived}
            onSelect={event => {
              keepOpen(event)
              sessionView.update(v => ({ ...v, archived: !v.archived }))
            }}
          >
            <Codicon className="text-muted-foreground" name="archive" size="0.8125rem" />
            {t.t('sidebar.filter.archived')}
          </DropdownMenuCheckboxItem>
        </DropdownMenuGroup>
        {hasMessaging && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuLabel>{t.t('sidebar.filter.source')}</DropdownMenuLabel>
              <DropdownMenuCheckboxItem
                checked={view.hideMessaging}
                onSelect={event => {
                  keepOpen(event)
                  sessionView.update(v => ({ ...v, hideMessaging: !v.hideMessaging }))
                }}
              >
                {t.t('sidebar.filter.hideMessagingChats')}
              </DropdownMenuCheckboxItem>
            </DropdownMenuGroup>
          </>
        )}
        {customized && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={() =>
                sessionView.update(v => ({
                  ...v,
                  ordering: DEFAULT_VIEW.ordering,
                  status: [],
                  archived: false,
                  hideMessaging: false,
                }))
              }
            >
              {t.t('sidebar.filter.resetToDefaults')}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
