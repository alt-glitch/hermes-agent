/** Shared chat filters and actions. Checks keep the menu open while the list updates. */
import { DropdownMenu } from 'radix-ui'
import type { ReactNode } from 'react'

import { useSources } from '../messaging/source-directory'
import { useCommands } from '../commands/commands'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { MessageKey } from '../i18n/types'
import {
  DEFAULT_VIEW,
  isCustomized,
  isGrouping,
  isOrdering,
  type Grouping,
  type Ordering,
  type RowState,
  type RowDetail,
} from '../sessions/view'
import { orderFor, resetOrder } from '../sessions/order'
import { profileLabel } from '../profiles/label'
import { markLoadedRead } from './session-actions'
import { Codicon } from '../ui/icon'
import './menu.css'
import './filter-menu.css'

const GROUP_ROWS: readonly { readonly id: Grouping; readonly icon: string; readonly label: MessageKey }[] = [
  { id: 'date', icon: 'clock', label: 'sidebar.filter.updated' },
  { id: 'profile', icon: 'account', label: 'sidebar.gatewayGroups.grouping' },
  { id: 'project', icon: 'root-folder', label: 'sidebar.filter.project' },
  { id: 'status', icon: 'pulse', label: 'sidebar.filter.status' },
]

const ORDER_ROWS: readonly { readonly id: Ordering; readonly icon: string; readonly label: MessageKey }[] = [
  { id: 'updated', icon: 'clock', label: 'sidebar.filter.updated' },
  { id: 'created', icon: 'add', label: 'sidebar.filter.created' },
  { id: 'status', icon: 'pulse', label: 'sidebar.filter.status' },
  { id: 'tokens', icon: 'symbol-numeric', label: 'sidebar.filter.tokens' },
  { id: 'cost', icon: 'credit-card', label: 'sidebar.filter.cost' },
]

const DETAIL_ROWS: readonly { readonly id: RowDetail; readonly label: MessageKey }[] = [
  { id: 'updated', label: 'sidebar.filter.updated' },
  { id: 'preview', label: 'sidebar.filter.preview' },
  { id: 'profile', label: 'sidebar.filter.profile' },
  { id: 'tokens', label: 'sidebar.filter.tokens' },
  { id: 'cost', label: 'sidebar.filter.cost' },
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
  scoped = false,
  hasMessaging,
  children,
}: {
  readonly className: string
  readonly scoped?: boolean
  readonly hasMessaging: boolean
  readonly children: ReactNode
}) => {
  const { run } = useCommands()
  const sources = useSources()
  const services = useServices()
  const { t, sessionView, navigate } = services
  const view = useStore(sessionView)
  const profiles = useStore(services.profiles.state, state => state.value?.profiles)
  const names = profiles?.map(profile => profile.name) ?? [services.backends.home()]
  const manual = useStore(services.prefs, prefs =>
    (t.shell === 'portal' ? names : [null]).some(
      agent => orderFor(prefs, services.backends.connection, agent).ids.length > 0,
    ),
  )
  const customized = isCustomized(view) || manual
  const group = GROUP_ROWS.find(option => option.id === view.grouping)
  const toggleStatus = (state: RowState): void =>
    sessionView.update(v => ({
      ...v,
      status: v.status.includes(state) ? v.status.filter(s => s !== state) : [...v.status, state],
    }))
  return (
    <DropdownMenu.Root
      onOpenChange={open => {
        if (open) sources.inspect()
      }}
    >
      <DropdownMenu.Trigger asChild>
        <button
          aria-label={t.t('sidebar.filter.filters')}
          className={className}
          data-active={customized ? '' : undefined}
          type="button"
        >
          {children}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="start" className="menu filter-menu" collisionPadding={8} sideOffset={4}>
          <DropdownMenu.Group>
            <Sub label={t.t('sidebar.filter.grouping')} value={t.t(group?.label ?? 'sidebar.filter.updated')}>
              <DropdownMenu.RadioGroup
                value={view.grouping}
                onValueChange={grouping => {
                  if (isGrouping(grouping)) sessionView.update(v => ({ ...v, grouping }))
                }}
              >
                {GROUP_ROWS.map(row => (
                  <DropdownMenu.RadioItem
                    key={row.id}
                    className="menu-item"
                    onSelect={keepOpen}
                    value={row.id}
                  >
                    <Codicon className="menu-icon" name={row.icon} />
                    <span className="menu-label">{t.t(row.label)}</span>
                    <Check checked={view.grouping === row.id} />
                  </DropdownMenu.RadioItem>
                ))}
              </DropdownMenu.RadioGroup>
            </Sub>
            <Sub label={t.t('sidebar.filter.ordering')} value={manual ? t.t('sidebar.filter.manual') : ''}>
              <DropdownMenu.RadioGroup
                onValueChange={value => {
                  if (isOrdering(value)) {
                    if (manual) resetOrder(services, names)
                    sessionView.update(v => ({ ...v, ordering: value }))
                  }
                }}
                value={manual ? 'manual' : view.ordering}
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
                    <Check checked={!manual && view.ordering === row.id} />
                  </DropdownMenu.RadioItem>
                ))}
              </DropdownMenu.RadioGroup>
            </Sub>
            <Sub label={t.t('sidebar.filter.show')}>
              {DETAIL_ROWS.filter(row => row.id !== 'preview' || view.cards).map(({ id, label }) => {
                const checked = view.details.includes(id)
                return (
                  <DropdownMenu.CheckboxItem
                    className="menu-item"
                    key={id}
                    checked={checked}
                    onCheckedChange={value =>
                      sessionView.update(v => ({
                        ...v,
                        details: value === true ? [...v.details, id] : v.details.filter(item => item !== id),
                      }))
                    }
                    onSelect={keepOpen}
                  >
                    <span className="menu-label">{t.t(label)}</span>
                    <Check checked={checked} />
                  </DropdownMenu.CheckboxItem>
                )
              })}
            </Sub>
            <DropdownMenu.CheckboxItem
              checked={view.cards}
              className="menu-item"
              onSelect={keepOpen}
              onCheckedChange={value => sessionView.update(v => ({ ...v, cards: value === true }))}
            >
              <Codicon className="menu-icon" name="inbox" />
              <span className="menu-label">{t.t('sidebar.filter.inboxStyle')}</span>
              <Check checked={view.cards} />
            </DropdownMenu.CheckboxItem>
          </DropdownMenu.Group>
          <DropdownMenu.Separator className="menu-separator" />
          <DropdownMenu.Group>
            <DropdownMenu.Label className="menu-heading">{t.t('sidebar.filter.filters')}</DropdownMenu.Label>
            <Sub label={t.t('sidebar.filter.status')}>
              {STATUS_ROWS.map(row => {
                const id = row.id
                const checked = view.status.includes(id)
                return (
                  <DropdownMenu.CheckboxItem
                    checked={checked}
                    className="menu-item"
                    key={id}
                    onCheckedChange={() => toggleStatus(id)}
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
              {!scoped &&
                profiles?.map(profile => (
                  <DropdownMenu.CheckboxItem
                    className="menu-item"
                    key={profile.name}
                    checked={view.profiles.includes(profile.name)}
                    onCheckedChange={checked =>
                      sessionView.update(v => ({
                        ...v,
                        profiles:
                          checked === true
                            ? [...v.profiles, profile.name]
                            : v.profiles.filter(name => name !== profile.name),
                      }))
                    }
                    onSelect={keepOpen}
                  >
                    <span className="menu-label">{profile.display_name || profile.name}</span>
                    <Check checked={view.profiles.includes(profile.name)} />
                  </DropdownMenu.CheckboxItem>
                ))}
              {!scoped && <DropdownMenu.Separator className="menu-separator" />}
              <DropdownMenu.Item
                className="menu-item"
                onSelect={() => navigate({ kind: 'page', page: 'profiles', query: { create: '1' } })}
              >
                <span className="menu-label">{t.t('profiles.newProfile')}</span>
              </DropdownMenu.Item>
              <DropdownMenu.Item className="menu-item" onSelect={() => run('profile.import')}>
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
            {(hasMessaging || view.hideMessaging || sources.enabled) && (
              <>
                <DropdownMenu.Label className="menu-heading">
                  {t.t('sidebar.filter.source')}
                </DropdownMenu.Label>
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
              </>
            )}
            {customized && (
              <DropdownMenu.Item
                className="menu-item"
                onSelect={() => {
                  if (manual) resetOrder(services, names)
                  sessionView.set(DEFAULT_VIEW)
                }}
              >
                <span className="menu-label">{t.t('sidebar.filter.resetToDefaults')}</span>
              </DropdownMenu.Item>
            )}
          </DropdownMenu.Group>
          <DropdownMenu.Separator className="menu-separator" />
          <DropdownMenu.Item className="menu-item" onSelect={() => void markLoadedRead(services)}>
            <span className="menu-label">{t.t('sidebar.markAllRead')}</span>
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
