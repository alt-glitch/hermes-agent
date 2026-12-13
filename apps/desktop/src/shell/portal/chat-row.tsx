/** A chat row in the Chats panel (main `simplified-session-list.tsx` SessionRow) and a chat with its branches. */

import type { Session } from '@hermes/wire'
import { createContext, useContext, useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import type { SearchRow } from '../../sessions/search'
import { branchLabel, collapsedBranches, type BranchGroup } from '../../sessions/branches'
import { type OrderHandlers } from '../../sessions/order'
import '../../sessions/order.css'
import { useSources } from '../../messaging/source-directory'
import { messagingSource } from '../../messaging/sources'
import { SourceBadge } from './source-badge'
import { WorkerDetails } from './worker-details'
import { highlighted } from '../../sessions/card'
import { useSessionColor } from '../../sessions/appearance'
import { sessionTitle } from '../../sessions/title'
import { useOpenSession, useRowLive } from '../../sessions/open'
import type { Translator } from '../../i18n/load'
import { BranchMarker } from '../../sessions/branch-marker'
import { SessionMenu } from '../../menus/session-menu'
import { useRowMenu } from '../../menus/menu'
import { useCommands } from '../../commands/commands'
import { buttonVariants } from '../../ui/button'
import { cn } from '../../ui/cn'
import { PixelIcon } from '../../ui/pixel-icon'
import { rowAge } from '../../ui/time'
import './chats-panel.css'
import './portal-sidebar.css'
import './portal-sidebar-indicators.css'

export const Announce = createContext<(text: string) => void>(() => undefined)

export const ChatRow = ({
  session,
  parent,
  reorder,
  profile,
  agent,
  now,
  t,
}: {
  readonly session: SearchRow
  readonly parent?: Session | undefined
  readonly reorder?: OrderHandlers | undefined
  readonly profile: string
  readonly agent: string | null
  readonly now: number
  readonly t: Translator
}) => {
  // main's portal rows show the title, then the agent (Pinned) and the age or live state; Classic's
  // row details and card style do not reach them.
  const ownerName = agent
  const open = useOpenSession(profile, session)
  const { pinDrag } = useCommands()
  const pinnable = !session.archived && !session.pinned
  const source = messagingSource(session.source, useSources().labels)
  const live = useRowLive(profile, session.id)
  const color = useSessionColor(profile, session)
  const context = useRowMenu()
  const announce = useContext(Announce)
  const stored = sessionTitle(session)
  const title =
    branchLabel(session, parent) ??
    (session.title?.trim() || session.preview.trim() ? stored : (live.name ?? stored))
  // HADESK-284 in main: the list announces a chat that starts waiting on the user, once.
  const previous = useRef(live.state)
  useEffect(() => {
    if (previous.current !== live.state && live.state === 'needs-input')
      announce(`${title}: ${t.t('sidebar.row.needsInput')}`)
    previous.current = live.state
  }, [announce, live.state, t, title])
  const stateLabel =
    live.state === 'working'
      ? t.t('sidebar.row.statusWorking')
      : live.state === 'needs-input'
        ? t.t('sidebar.row.statusNeedsInput')
        : live.state === 'running'
          ? t.t('sidebar.row.statusBackgroundSimple')
          : null
  return (
    // The item is what a drag carries and reorders (main: the sortable ref sits on the item).
    <div
      className="portal-session-item"
      {...reorder}
      data-actions=""
      data-selected={open.selected}
      data-session-key={session.id}
      data-state={live.state}
      data-unread={session.unread}
      draggable={pinnable || !!reorder}
      onContextMenu={context.onContextMenu}
      onDragStart={event => {
        reorder?.onDragStart(event)
        if (pinnable) pinDrag.start(event, { profile, session: session.id })
      }}
    >
      <div
        aria-current={open.selected ? 'page' : undefined}
        className="portal-session-row"
        data-selected={open.selected}
        data-state={live.state}
        data-unread={session.unread}
        data-working={live.state === 'working' ? 'true' : undefined}
      >
        {/* main's row mark (PortalRowMark): the slot is always there; a live or unread chat fills it. */}
        <span
          aria-hidden="true"
          className="portal-row-mark"
          data-slot="session-status"
          data-state={live.state === 'idle' && session.unread ? 'unread' : live.state}
        >
          {(live.state !== 'idle' || session.unread) && (
            <span className="portal-chat-row-mark" data-state={live.state} />
          )}
        </span>
        <BranchMarker profile={profile} session={session} parent={parent} />
        <WorkerDetails profile={profile} session={session.id} state={live.state}>
          <button
            aria-label={
              source || stateLabel
                ? [
                    title,
                    source?.label,
                    live.state === 'needs-input' ? t.t('sidebar.row.needsInput') : stateLabel,
                  ]
                    .filter(Boolean)
                    .join(', ')
                : undefined
            }
            className="portal-session-open"
            data-slot="row-button"
            onClick={open.go}
            title={session.match?.snippet}
            type="button"
          >
            <span className="portal-session-title" data-slot="session-title" style={{ color }}>
              {highlighted(title, session.match)}
            </span>
          </button>
        </WorkerDetails>
        <span className="portal-session-meta" data-slot="session-meta">
          {ownerName !== null && (
            <>
              <span
                aria-label={`${t.t('simplifiedAgents.agents')}: ${ownerName}`}
                className="portal-session-meta-agent"
              >
                {ownerName}
              </span>
              <span aria-hidden="true" className="portal-session-meta-sep">
                ·
              </span>
            </>
          )}
          {source && <SourceBadge source={source} open={open.go} />}
          {stateLabel === null ? (
            <time dateTime={new Date(session.last_active_at * 1000).toISOString()}>
              <span aria-hidden>{rowAge(t, now, session.last_active_at * 1000)}</span>
            </time>
          ) : (
            <span aria-hidden className="portal-chat-row-state" data-state={live.state}>
              {stateLabel}
            </span>
          )}
        </span>
      </div>
      <SessionMenu
        menu={context.menu}
        chat={{ profile, session: session.id }}
        className={cn(buttonVariants({ size: 'icon-xs', variant: 'ghost' }), 'portal-row-action')}
        label={`${t.t('sidebar.row.sessionActions')}: ${title}`}
        row={session}
        title={title}
      >
        <PixelIcon name="more-horizontal" />
      </SessionMenu>
    </div>
  )
}

export const BranchRows = ({
  group,
  now,
  searching = false,
  reorder,
}: {
  readonly group: BranchGroup
  readonly now: number
  readonly searching?: boolean
  readonly reorder?: OrderHandlers | undefined
}) => {
  const { t, route, backends } = useServices()
  const {
    item: { session, profile },
    branches,
  } = group
  const [expanded, setExpanded] = useState(false)
  const selected = useStore(route, r =>
    r.kind === 'session' && (r.owner?.profile ?? backends.home()) === profile ? r.session : null,
  )
  const visible = expanded || searching ? branches : collapsedBranches(branches, selected)
  const count = branches.length - visible.length
  return (
    <>
      <ChatRow agent={null} now={now} profile={profile} session={session} t={t} reorder={reorder} />
      {visible.map(row => (
        <ChatRow
          agent={null}
          key={row.session.id}
          now={now}
          profile={profile}
          session={row.session}
          parent={session}
          t={t}
        />
      ))}
      {count > 0 && (
        <button className="portal-more-branches" onClick={() => setExpanded(true)} type="button">
          {t.t('features.portalBranch.moreBranches', { count })}
        </button>
      )}
    </>
  )
}
