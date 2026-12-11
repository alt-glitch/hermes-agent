/**
 * The portal shell's global rail: the wing badge, the brand, search, one row per destination,
 * notifications and settings at the foot, and the edge that resizes or folds it.
 */

import { useState, type ReactNode } from 'react'

import robot from '../../assets/figma-rail-robot.svg'
import wing from '../../assets/catalog-wing-retro.svg'
import { areaOf, type Area, type Route } from '../../app/routes'
import { useCommands } from '../../commands/commands'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Codicon, MaskIcon } from '../../ui/icon'
import { NotificationTray } from '../../menus/notification-tray'
import './rail.css'

interface Destination {
  readonly area: Area
  readonly label: string
  readonly icon: ReactNode
  readonly route: Route
}

const RailRow = ({
  label,
  icon,
  active,
  expanded,
  count,
  onClick,
}: {
  readonly label: string
  readonly icon: ReactNode
  readonly active: boolean
  readonly expanded?: boolean | undefined
  readonly count?: number
  readonly onClick: () => void
}) => (
  <button
    aria-current={active ? 'page' : undefined}
    aria-expanded={expanded}
    aria-label={label}
    className="portal-nav-row"
    onClick={onClick}
    type="button"
  >
    <span aria-hidden className="portal-nav-row-icon">
      {icon}
    </span>
    <span className="portal-nav-row-label">{label}</span>
    {count !== undefined && count > 0 && (
      <span aria-hidden className="portal-nav-row-count">
        {count}
      </span>
    )}
  </button>
)

const page = (name: Area): Route =>
  name === 'chat' || name === 'extension' ? { kind: 'new-chat' } : { kind: 'page', page: name, query: {} }

export const Rail = () => {
  const { t, route, navigate, chatsOpen, bridge } = useServices()
  // A chat's own window has no Inbox: the inbox belongs to the app's main window (main's rail).
  const ownWindow = bridge.boot.window.kind === 'session'
  const area = useStore(route, areaOf)
  const chatsShown = useStore(chatsOpen)
  const { context } = useCommands()
  const [collapsed, setCollapsed] = useState(false)

  const destinations: readonly Destination[] = [
    {
      area: 'chat',
      label: t.t('simplifiedAgents.chats'),
      icon: <Codicon name="comment-discussion" />,
      route: page('chat'),
    },
    {
      area: 'profiles',
      label: t.t('profiles.title'),
      icon: <MaskIcon className="portal-rail-robot" src={robot} />,
      route: page('profiles'),
    },
    {
      area: 'connections',
      label: t.t('features.connections.page.title'),
      icon: <Codicon name="symbol-misc" />,
      route: page('connections'),
    },
    {
      area: 'capabilities',
      label: 'Hermes Market',
      icon: <Codicon name="plug" />,
      route: page('capabilities'),
    },
    {
      area: 'artifacts',
      label: t.t('simplifiedAgents.library'),
      icon: <Codicon name="files" />,
      route: page('artifacts'),
    },
    { area: 'cron', label: t.t('cron.title'), icon: <Codicon name="clock" />, route: page('cron') },
    ...(ownWindow
      ? []
      : [
          {
            area: 'inbox',
            label: t.t('sidebar.nav.inbox'),
            icon: <Codicon name="inbox" />,
            route: page('inbox'),
          } as const,
        ]),
  ]

  return (
    <nav
      aria-label={t.t('updates.appName')}
      className="portal-rail"
      data-collapsed={collapsed}
      data-glass-rail=""
    >
      <div className="portal-nav-header">
        <button
          aria-expanded={!collapsed}
          aria-label="Collapse sidebar"
          className="portal-nav-wing-badge"
          onClick={() => setCollapsed(!collapsed)}
          type="button"
        >
          <MaskIcon className="portal-nav-wing-glyph" src={wing} />
        </button>
        <span className="portal-nav-brand">Hermes Agent</span>
        <button
          aria-label={t.t('titlebar.search')}
          className="portal-nav-search-btn"
          onClick={() => context.togglePalette()}
          title={t.t('titlebar.searchTitle')}
          type="button"
        >
          <Codicon name="search" />
        </button>
      </div>
      <div className="portal-rail-group portal-rail-core">
        {destinations.map(destination => {
          const active = destination.area === area
          const panel = destination.area === 'chat' && active
          return (
            <RailRow
              active={active}
              expanded={panel ? chatsShown : undefined}
              icon={destination.icon}
              key={destination.area}
              label={destination.label}
              onClick={() => (panel ? chatsOpen.set(!chatsShown) : navigate(destination.route))}
            />
          )
        })}
      </div>
      <div className="portal-rail-group portal-rail-foot">
        <NotificationTray />
        <RailRow
          active={area === 'settings'}
          icon={<Codicon name="settings-gear" />}
          label={t.t('commandCenter.settings')}
          onClick={() => navigate({ kind: 'page', page: 'settings', query: {} })}
        />
      </div>
      <div
        aria-label="Resize or collapse sidebar"
        aria-orientation="vertical"
        aria-valuemax={320}
        aria-valuemin={56}
        aria-valuenow={200}
        className="portal-nav-resize-handle"
        role="separator"
        tabIndex={0}
      />
      <span aria-live="polite" className="sr-only" />
    </nav>
  )
}
