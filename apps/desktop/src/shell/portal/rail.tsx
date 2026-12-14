/**
 * The portal shell's global rail: the wing badge, the brand, search, one row per destination,
 * notifications and settings at the foot, and the edge that resizes or folds it.
 */

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import robot from '../../assets/figma-rail-robot.svg'
import wing from '../../assets/catalog-wing-retro.svg'
import { areaOf, type Area, type Route } from '../../app/routes'
import { useCommands } from '../../commands/commands'
import { InboxBadge, useHasInbox } from '../../inbox/context'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Codicon, MaskIcon } from '../../ui/icon'
import { NotificationTray } from '../../menus/notification-tray'
import { RAIL_WIDTH, setRailWidth, toggleRail, useProfileRail } from '../../panes/visibility'
import './rail.css'

interface Destination {
  readonly area: Area
  readonly marker?: string
  readonly label: string
  readonly icon: ReactNode
  readonly route: Route
}

const RailRow = ({
  label,
  icon,
  active,
  expanded,
  marker,
  badge,
  spot,
  onClick,
}: {
  readonly label: string
  readonly icon: ReactNode
  readonly active: boolean
  readonly expanded?: boolean | undefined
  readonly marker?: string | undefined
  readonly badge?: ReactNode
  /** The place a discovery splash row lights (main `data-nav-spot`, the area's id). */
  readonly spot: string
  readonly onClick: () => void
}) => (
  <button
    aria-current={active ? 'page' : undefined}
    aria-expanded={expanded}
    aria-label={label}
    className="portal-nav-row"
    data-nav-spot={spot}
    data-tour={marker}
    onClick={onClick}
    type="button"
  >
    <span aria-hidden className="portal-nav-row-icon">
      {icon}
    </span>
    <span className="portal-nav-row-label">{label}</span>
    {badge}
  </button>
)

const page = (name: Area): Route =>
  name === 'chat' || name === 'extension' ? { kind: 'new-chat' } : { kind: 'page', page: name, query: {} }

const FOLDED = 80
const MIN_WIDTH = 200
const MAX_WIDTH = 240
const bounded = (width: number) =>
  Number.isFinite(width) ? Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, width))) : MIN_WIDTH

export const Rail = ({ sheet = false }: { readonly sheet?: boolean }) => {
  const services = useServices()
  const { t, route, navigate, chatsOpen, chat } = services
  const showInbox = useHasInbox()
  const area = useStore(route, areaOf)
  const chatsShown = useStore(chatsOpen)
  const { context } = useCommands()
  const expanded = useProfileRail()
  const remembered = useStore(services.prefs, values => bounded(Number(values[RAIL_WIDTH])))
  const drag = useRef<{ id: number; start: number; width: number; direction: number } | null>(null)
  const [preview, setPreview] = useState<number | null>(null)
  const width = sheet ? FOLDED : (preview ?? (expanded ? remembered : FOLDED))
  const collapsed = width < 160
  // main: mirror the live rail width onto :root so the frame, overlays and status bar stay aligned.
  useLayoutEffect(() => {
    if (sheet) return
    const root = document.documentElement
    root.style.setProperty('--portal-rail-width', `${width}px`)
    root.dataset['globalNavCollapsed'] = collapsed ? 'true' : 'false'
    return () => {
      root.style.removeProperty('--portal-rail-width')
      delete root.dataset['globalNavCollapsed']
    }
  }, [collapsed, sheet, width])
  // Announced only when the rail folds or opens, never on mount (main: the live region starts empty).
  const [announced, setAnnounced] = useState({ expanded, text: '' })
  if (!sheet && announced.expanded !== expanded)
    setAnnounced({ expanded, text: expanded ? 'Sidebar expanded' : 'Sidebar collapsed' })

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
      marker: 'sidebar-nav-messaging',
      label: t.t('features.connections.page.title'),
      icon: <Codicon name="symbol-misc" />,
      route: page('connections'),
    },
    {
      area: 'capabilities',
      marker: 'sidebar-nav-capabilities',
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
    ...(!showInbox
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
      style={{ width }}
    >
      <div className="portal-nav-header">
        <button
          aria-expanded={sheet ? undefined : !collapsed}
          aria-label={sheet ? t.t('titlebar.search') : collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={
            sheet
              ? t.t('titlebar.searchTitle')
              : collapsed
                ? t.t('titlebar.showSidebar')
                : t.t('titlebar.hideSidebar')
          }
          className="portal-nav-wing-badge"
          onClick={() => (sheet ? context.togglePalette() : toggleRail(services))}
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
              badge={destination.area === 'inbox' ? <InboxBadge /> : null}
              expanded={panel ? chatsShown : undefined}
              icon={destination.icon}
              key={destination.area}
              marker={destination.marker}
              label={destination.label}
              spot={destination.area}
              onClick={() =>
                panel
                  ? chatsOpen.set(!chatsShown)
                  : navigate(destination.area === 'chat' ? chat.get() : destination.route)
              }
            />
          )
        })}
      </div>
      <div className="portal-rail-group portal-rail-foot">
        <NotificationTray />
        <RailRow
          active={area === 'settings'}
          icon={<Codicon name="settings-gear" />}
          spot="settings"
          label={t.t('commandCenter.settings')}
          onClick={() => navigate({ kind: 'page', page: 'settings', query: {} })}
        />
      </div>
      <div
        aria-label={collapsed ? 'Expand sidebar' : 'Resize or collapse sidebar'}
        aria-orientation="vertical"
        aria-valuemax={MAX_WIDTH}
        aria-valuemin={FOLDED}
        aria-valuenow={width}
        aria-valuetext={collapsed ? 'Collapsed' : `Expanded, ${width} pixels wide`}
        className="portal-nav-resize-handle"
        hidden={sheet}
        role="separator"
        tabIndex={0}
        onKeyDown={event => {
          if (event.key === 'Enter' || event.key === ' ') toggleRail(services)
          else if (event.key === 'ArrowRight')
            setRailWidth(services, expanded ? bounded(width + 8) : remembered)
          else if (event.key === 'ArrowLeft' && expanded)
            setRailWidth(services, width <= MIN_WIDTH ? null : bounded(width - 8))
          else return
          event.preventDefault()
          event.stopPropagation()
        }}
        onPointerDown={event => {
          if (event.button !== 0 || !event.isPrimary) return
          const handle = event.currentTarget
          const direction = getComputedStyle(handle).direction === 'rtl' ? -1 : 1
          handle.setPointerCapture(event.pointerId)
          drag.current = { id: event.pointerId, start: event.clientX, width, direction }
        }}
        onPointerMove={event => {
          const current = drag.current
          if (current?.id !== event.pointerId) return
          const next = current.width + current.direction * (event.clientX - current.start)
          setPreview(Math.round(Math.max(FOLDED, Math.min(MAX_WIDTH, next))))
        }}
        onPointerUp={event => {
          const current = drag.current
          if (current?.id !== event.pointerId) return
          drag.current = null
          setPreview(null)
          const delta = (event.clientX - current.start) * current.direction
          if (Math.abs(delta) < 3) return toggleRail(services)
          // Reopening the icon strip needs less travel than folding an expanded rail.
          const next = current.width + delta
          const fold = current.width === FOLDED ? next <= 120 : next < 160
          setRailWidth(services, fold ? null : bounded(next))
        }}
        onLostPointerCapture={event => {
          if (drag.current?.id === event.pointerId) {
            drag.current = null
            setPreview(null)
          }
        }}
      />
      {!sheet && (
        <span aria-live="polite" className="sr-only">
          {announced.text}
        </span>
      )}
    </nav>
  )
}
