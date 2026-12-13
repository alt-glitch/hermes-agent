/**
 * The portal shell's chat list beside the rail: pinned chats, then every agent (profile) on each
 * machine with its chats. Rows come from each profile's `sessions.list`; the open chat (a new chat
 * not yet sent counts) is shown under its agent.
 */

import type { Profile, Session } from '@hermes/wire'
import { createContext, useContext, useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { useGateways } from '../../gateways/use-gateways'
import { BackendMenu } from '../../menus/backend-menu'
import { useMachineStatus } from '../../gateways/machine-status'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { SearchMore } from '../../sessions/search-more'
import type { SearchRow } from '../../sessions/search'
import { branchGroups, branchLabel, collapsedBranches, type BranchGroup } from '../../sessions/branches'
import { AgentHeader } from './agent-header'
import { SectionHeader } from './section-header'
import { HiddenAgents } from './hidden-agents'
import {
  agentKey,
  expandedAgent,
  expandSidebarRow,
  hiddenAgents,
  HIDDEN,
  PINNED_OPEN,
  showSection,
} from '../../sessions/agent-list'
import { AgentSections } from './agent-sections'
import { useNewAgentChat, useTouchActions, useRevealAgent } from './agent-controls'
import { useChatLimits, useChatWindow } from './chat-window'
import { AgentScreen } from './agent-screen'
import { usePinOrder, useProjectOrder, type SidebarOrder, type OrderHandlers } from '../../sessions/order'
import '../../sessions/order.css'
import { useDivisions } from '../../sessions/grouped'
import { fileProjects } from '../../sessions/project-groups'
import { useProjectCounts } from '../../sessions/project-pages'
import { ProjectRow } from './project-row'
import { useLiveSummary } from './live-summary'
import { SourceDirectory, useSources } from '../../messaging/source-directory'
import { messagingSource } from '../../messaging/sources'
import { SourceBadge } from './source-badge'
import { WorkerDetails } from './worker-details'
import { GroupRows, useGroupRows } from '../../bots/group-rows'
import { highlighted } from '../../sessions/card'
import { profileScope, rowKey } from '../../sessions/every-profile'
import { ListMore } from '../../sessions/list-more'
import { pinHint } from '../../sessions/pinned'
import { useListed } from '../../sessions/listed'
import { useSessionColor } from '../../sessions/appearance'
import { ActiveFilters, FilterMenu } from '../../menus/filter-menu'
import { sessionTitle } from '../../sessions/title'
import { useOpenSession, useRowLive } from '../../sessions/open'
import { useSidebarSearch, type SidebarSearch } from '../../sessions/sidebar-search'
import type { Translator } from '../../i18n/load'
import { BranchMarker } from '../../sessions/branch-marker'
import { SessionMenu } from '../../menus/session-menu'
import { useRowMenu } from '../../menus/menu'
import { useCommands } from '../../commands/commands'
import { NewChatPicker } from '../../menus/new-chat-picker'
import { AgentMenu } from '../../menus/agent-menu'
import { markLoadedRead } from '../../menus/session-actions'
import { Button, buttonVariants } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Codicon } from '../../ui/icon'
import { PixelIcon } from '../../ui/pixel-icon'
import { rowAge } from '../../ui/time'
import './chats-panel.css'
import './portal-sidebar.css'
import './portal-sidebar-indicators.css'
import { agentName } from '../../profiles/label'
import { AgentOrb } from '../../ui/agent-orb'

const MACHINE = 'settings.gateway.webappHostTitle'

/** Where a row says what the list's live region announces (one polite region per list). */
const Announce = createContext<(text: string) => void>(() => undefined)

const ChatRow = ({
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
    <div
      className="portal-session-item"
      data-actions=""
      data-selected={open.selected}
      data-session-key={session.id}
      data-state={live.state}
      data-unread={session.unread}
      onContextMenu={context.onContextMenu}
    >
      <div
        aria-current={open.selected ? 'page' : undefined}
        className="portal-session-row"
        {...reorder}
        data-selected={open.selected}
        data-state={live.state}
        data-unread={session.unread}
        data-working={live.state === 'working' ? 'true' : undefined}
        draggable={pinnable || !!reorder}
        onDragStart={event => {
          reorder?.onDragStart(event)
          if (pinnable) pinDrag.start(event, { profile, session: session.id })
        }}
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

const BranchRows = ({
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

const AgentGroup = ({
  agent,
  history,
  machine,
  openDraft,
  now,
  agentOrder,
  current,
  touch,
  limit,
  isHidden,
  search,
}: {
  readonly agentOrder: SidebarOrder | undefined
  readonly current: boolean
  readonly touch: boolean
  readonly limit: number | undefined
  readonly isHidden: boolean
  readonly agent: Profile
  readonly history: ReturnType<typeof useListed>
  readonly machine: string
  readonly openDraft: boolean
  readonly now: number
  readonly search: SidebarSearch | undefined
}) => {
  const services = useServices()
  const { t, workspace } = services
  const profile = agent.name
  const contextMenu = useRowMenu()
  const { bots } = useCommands()
  const start = useNewAgentChat(profile)
  const heading = useRevealAgent(current)
  const opening = useStore(bots.opening, name => name === profile)
  const folded = useStore(
    services.prefs,
    prefs => !expandedAgent(prefs, services.backends.connection, profile),
  )
  const listed = (history.listed.get(profile) ?? NONE).map(row => row.session)
  const searching = !!search
  const { archived, status, hideMessaging } = useStore(services.sessionView)
  const matches = search?.matches ?? history.matches.get(profile) ?? NONE
  const sessions = searching ? matches : matches.filter(({ session }) => !session.pinned || session.archived)
  const showDraft = openDraft && !searching && !status.length && !archived
  const projects = workspace.projectsFor(profile)
  useEffect(() => projects.ensure(), [projects])
  const names = useStore(projects.state, page => page.value?.projects ?? NONE)
  // Once the profile is fully loaded its matching rows are authoritative.
  // Open those projects directly without replacing them with a mixed history page.
  const matchingProjects = searching || ((archived || !!status.length) && !history.incomplete.has(profile))
  const counts = useProjectCounts(profile, names, matchingProjects)
  const pending = useStore(workspace.tabs.active, tab =>
    showDraft && profile === tab.profile ? tab.project : null,
  )
  const {
    groups,
    loose: rows,
    context,
  } = fileProjects(names, sessions, archived ? listed.filter(session => session.archived) : listed)
  const orderedProjects = useProjectOrder(profile, groups, matchingProjects)
  const draft = showDraft ? (
    // main's provisional row: the unsent draft under its agent, selectable, with no history to act on.
    <div aria-current="page" className="portal-session-row" data-provisional="true">
      <span aria-hidden="true" className="portal-row-mark" data-slot="session-status" data-state="idle" />
      <button
        aria-current="page"
        aria-label={t.t('sidebar.row.untitledPlaceholder')}
        className="portal-session-open portal-chat-row-draft"
        data-slot="row-button"
        onClick={() => document.querySelector<HTMLElement>('[data-composer-input]')?.focus()}
        type="button"
      >
        <span className="portal-session-title" data-slot="session-title">
          {t.t('sidebar.row.untitledPlaceholder')}
        </span>
      </button>
    </div>
  ) : null
  const { entries, order } = useDivisions(rows, [profile], now)
  // main's portal list is flat: its ordering sorts, it never draws date or state dividers (those
  // are Classic's sessions-section, whose saved grouping a migrated user may still carry).
  const grouped = entries.filter(entry => entry.kind === 'row')
  const fold = useChatWindow(profile, grouped, now, limit)
  const name = agentName(profile, agent.display_name)
  const summary = useLiveSummary(
    profile,
    name,
    folded && !searching ? sessions.map(row => row.session) : null,
  )
  const count = matches.length
  const page = useStore((archived ? services.archivedSessions : services.sessions)(profile).state)
  const more = searching ? !!search.more : !!page.value?.next
  const loading = search?.loading ?? (page.status === 'loading' || page.status === 'idle')
  const failed = search?.failed ?? page.status === 'failed'
  const caption = count
    ? t.t(
        more && !archived && !status.length && !hideMessaging && !searching
          ? 'simplifiedAgents.chatCountAtLeast'
          : 'simplifiedAgents.chatCount',
        { count },
      )
    : t.t(loading ? 'sidebar.loading' : failed ? 'sidebar.projectLoadFailed' : 'simplifiedAgents.noChats')
  // A failed first page has no rows or cursor, but its Retry button still needs a disclosure.
  const empty =
    !more && count === 0 && (searching || (!showDraft && !groups.size && !history.incomplete.has(profile)))
  return (
    <div
      aria-current={current || undefined}
      aria-label={`${name} · ${machine}`}
      className="portal-agent-group"
      data-slot="agent-group"
      role="group"
    >
      <div
        ref={heading}
        className="portal-agent-card"
        data-active-agent={current ? '' : undefined}
        data-slot="agent-heading"
        onContextMenu={contextMenu.onContextMenu}
      >
        <svg aria-hidden="true" className="portal-agent-outline">
          <rect pathLength={1} rx={9} ry={9} />
        </svg>
        <button
          {...agentOrder?.drag}
          aria-busy={opening}
          aria-label={summary?.label ?? name}
          className="portal-agent-chat"
          data-slot="row-button"
          disabled={opening}
          onClick={() => void bots.open(profile)}
          type="button"
        >
          <AgentOrb className="portal-agent-avatar" profile={profile} />
          <span className="portal-agent-text">
            <span className="portal-agent-name">{name}</span>
            <span className="portal-agent-subtitle">{summary?.content ?? caption}</span>
          </span>
        </button>
        <AgentMenu
          className={cn(buttonVariants({ size: 'icon-xs', variant: 'ghost' }), 'portal-agent-menu-trigger')}
          order={agentOrder}
          newChat={touch ? start : undefined}
          hidden={isHidden}
          menu={contextMenu.menu}
          label={`${t.t('features.hiddenAgent.actions')}: ${name} · ${machine}`}
          agent={agent}
        >
          <PixelIcon name="more-vertical" />
        </AgentMenu>
        <Button
          aria-label={`${t.t('features.hiddenAgent.newChat')}: ${name}`}
          className="portal-agent-new"
          onClick={start}
          size="icon-xs"
          title={t.t('features.hiddenAgent.newChat')}
          variant="ghost"
        >
          <PixelIcon name="plus" />
        </Button>
        {!empty && (
          <Button
            aria-expanded={searching || !folded}
            aria-label={`${t.t(searching || !folded ? 'common.collapse' : 'common.expand')}: ${name}`}
            className="portal-agent-collapse"
            disabled={searching}
            onClick={() =>
              expandSidebarRow(services, agentKey(services.backends.connection, profile), folded)
            }
            size="icon-xs"
            variant="ghost"
          >
            <span className="portal-caret-flip">
              <PixelIcon name="chevron-down" />
            </span>
          </Button>
        )}
      </div>
      {!empty && (searching || !folded) && (
        <div className="portal-agent-body-clip portal-agent-chats">
          <div className="portal-agent-sessions">
            {!searching && <AgentScreen profile={profile} />}
            {orderedProjects.map(({ project, members, projectOrder }) => (
              <ProjectRow
                key={project.id}
                profile={profile}
                project={project}
                rows={members}
                counts={counts}
                projectOrder={projectOrder}
                context={context.get(project) ?? NONE}
                draft={pending === project.id ? draft : null}
                searching={matchingProjects}
                render={(group, reorder) => (
                  <BranchRows
                    key={group.item.session.id}
                    group={group}
                    now={now}
                    searching={searching}
                    reorder={reorder}
                  />
                )}
              />
            ))}
            {!names.some(project => project.id === pending) && draft}
            {searching ? (
              [
                ...branchGroups(
                  rows,
                  status.length ? NONE : (context.get(null) ?? NONE).map(session => ({ profile, session })),
                ).values(),
              ].map(group => <BranchRows key={group.item.session.id} group={group} now={now} searching />)
            ) : (
              <div data-loose-chats={profile} data-groups={fold.count} data-more={more}>
                {fold.entries.map(entry =>
                  entry.kind === 'row' ? (
                    <BranchRows
                      key={entry.item.session.id}
                      group={entry}
                      now={now}
                      reorder={order(entry.item, fold.shown)}
                    />
                  ) : null,
                )}
                <div className="portal-session-more-row" data-expanded={fold.extra > 0}>
                  {fold.more ? (
                    <button
                      type="button"
                      className="portal-session-more"
                      onClick={fold.more}
                      aria-expanded={fold.extra > 0}
                    >
                      {t.t('simplifiedAgents.showMoreChats')}
                    </button>
                  ) : (
                    <ListMore profile={profile} archived={archived} onPage={fold.page} />
                  )}
                  {fold.less && (
                    <button
                      type="button"
                      className="portal-session-less"
                      aria-expanded
                      onClick={event => {
                        const group = event.currentTarget.closest('.portal-agent-group')
                        fold.less?.()
                        requestAnimationFrame(() => group?.scrollIntoView({ block: 'nearest' }))
                      }}
                    >
                      {t.t('simplifiedAgents.showFewerChats')}
                    </button>
                  )}
                </div>
              </div>
            )}
            {searching && <SearchMore search={search} />}
            {!searching && <span aria-live="polite" className="sr-only" role="status" />}
          </div>
        </div>
      )}
    </div>
  )
}

export const ChatsPanel = ({ now }: { readonly now: number }) => (
  <SourceDirectory>
    <ChatList now={now} />
  </SourceDirectory>
)

const ChatList = ({ now }: { readonly now: number }) => {
  const services = useServices()
  const { t, backends } = services
  const roster = useStore(services.profiles.state)
  const all = roster.value?.profiles ?? NONE
  const filter = useStore(services.sessionView, view => view.profiles)
  const agentLabels = new Map(all.map(agent => [agent.name, agentName(agent.name, agent.display_name)]))
  const scope = new Set(profileScope([...agentLabels.keys()], null, filter))
  const profiles = all.filter(profile => scope.has(profile.name))
  const route = useStore(services.route)
  const { view } = useGateways(services.bridge)
  const active = view?.connections.find(row => row.id === view.active)
  const machine =
    active && (active.kind !== 'local' || active.label !== 'This device') ? active.label : t.t(MACHINE)
  const home = backends.home()
  const names = profiles.map(profile => profile.name)
  const history = useListed(names)
  const { labels } = useSources()
  const messaging = [...history.listed.values()].some(rows =>
    rows.some(({ session }) => messagingSource(session.source, labels)),
  )
  // main's header offers Mark all read while any listed chat is unread (portal-sidebar-head.tsx).
  const unread = [...history.listed.values()].some(rows => rows.some(({ session }) => session.unread))
  const [announcement, setAnnouncement] = useState<string | null>(null)
  const { bots, draftProfile, pinDrag } = useCommands()
  const pinning = useStore(pinDrag.active)
  const filtering = useStore(services.sessionView, filters => filters.archived || !!filters.status.length)
  const draft = useStore(draftProfile) ?? home
  const current = route.kind === 'session' ? (route.owner?.profile ?? home) : draft
  const { panel, limits } = useChatLimits(current)
  const touch = useTouchActions()
  const searchToggle = useRef<HTMLButtonElement>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const searching = query.trim() !== ''
  const pinnedFolded = useStore(services.prefs, prefs => prefs[PINNED_OPEN] === 'false')
  const hidden = hiddenAgents(useStore(services.prefs, prefs => prefs[HIDDEN]))
  const sorted = profiles.toSorted(
    (a, b) =>
      (agentLabels.get(a.name) ?? a.name).localeCompare(agentLabels.get(b.name) ?? b.name) ||
      a.name.localeCompare(b.name),
  )
  const key = (name: string) => agentKey(backends.connection, name)
  const tucked = sorted.filter(profile => hidden.has(key(profile.name)))
  const agents = sorted.filter(profile => searching || !hidden.has(key(profile.name)))
  const groups = useGroupRows(query)
  const search = useSidebarSearch(names, history.listed, query)
  const pinned = usePinOrder(
    searching
      ? [...search.byProfile.values()].flatMap(result =>
          result.matches.filter(({ session }) => session.pinned && !session.archived),
        )
      : history.pinned.filter(row => !hidden.has(key(row.profile))),
    searching,
  )
  const needle = query.trim().toLowerCase()
  const matched = agents.filter(agent => {
    if (!searching) return history.include(agent.name)
    const result = search.byProfile.get(agent.name)
    const label = agentLabels.get(agent.name) ?? agent.name
    // A partial search can still have older results or a retry to offer.
    return !!result?.matches.length || !!result?.more || label.toLowerCase().includes(needle)
  })
  const pending =
    searching && (search.pending || history.pending || groups.pending || roster.status === 'loading')
  const nothingFound = searching && roster.status === 'ready' && !pending && !matched.length && groups.empty
  const [machineFolded, setMachineFolded] = useState(false)
  const status = useMachineStatus()
  const collapsed = machineFolded && !searching
  const toggleAgents = t.t(
    collapsed ? 'shell.gatewayMenu.expandAgentsFor' : 'shell.gatewayMenu.collapseAgentsFor',
    { device: machine },
  )
  const closeSearch = (): void => {
    setQuery('')
    setSearchOpen(false)
    searchToggle.current?.focus()
  }
  return (
    <Announce value={setAnnouncement}>
      <div
        ref={panel}
        className="portal-sidebar portal-chats-panel flex h-full w-full flex-col bg-sidebar text-sidebar-foreground"
        data-slot="sidebar"
        data-tour="sessions-sidebar"
      >
        <div
          className="portal-sidebar-content scrollbar-fade flex min-h-0 flex-1 flex-col gap-2 overflow-x-hidden overflow-y-auto"
          data-slot="sidebar-content"
        >
          <div className="portal-sidebar-head" data-window-drag="">
            <div className="portal-sidebar-brand">
              <span className="portal-sidebar-wordmark">{t.t('simplifiedAgents.chats')}</span>
            </div>
            <div
              className="flex shrink-0 items-center gap-1 [-webkit-app-region:no-drag]"
              data-slot="portal-sidebar-head-actions"
            >
              {unread && (
                <Button
                  aria-label={t.t('sidebar.markAllRead')}
                  className="portal-sidebar-search-toggle"
                  onClick={() => void markLoadedRead(services)}
                  size="icon"
                  title={t.t('sidebar.markAllRead')}
                  variant="ghost"
                >
                  <Codicon name="check-all" size="1rem" />
                </Button>
              )}
              <FilterMenu
                className={cn(
                  buttonVariants({ size: 'icon', variant: 'ghost' }),
                  'portal-sidebar-search-toggle',
                )}
                hasMessaging={messaging}
              >
                <Codicon name="list-filter" size="1rem" />
              </FilterMenu>
              <Button
                ref={searchToggle}
                aria-expanded={searchOpen}
                aria-label={t.t('sidebar.searchAria')}
                className="portal-sidebar-search-toggle"
                data-open-chat-search
                onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
                size="icon"
                variant="ghost"
              >
                <PixelIcon name="search" />
              </Button>
            </div>
          </div>
          {searchOpen ? (
            <div className="portal-chat-search">
              <Codicon name="search" />
              <input
                aria-label={t.t('sidebar.searchAria')}
                autoFocus
                onChange={event => setQuery(event.currentTarget.value)}
                onKeyDown={event => {
                  if (event.key !== 'Escape' || event.nativeEvent.isComposing) return
                  event.preventDefault()
                  event.stopPropagation()
                  if (query === '') closeSearch()
                  else setQuery('')
                }}
                placeholder={t.t('sidebar.searchPlaceholder')}
                type="text"
                value={query}
              />
              {query !== '' && (
                <button
                  aria-label={t.t('sidebar.clearSearch')}
                  className="portal-chat-search-clear"
                  onClick={closeSearch}
                  type="button"
                >
                  <Codicon name="close" />
                </button>
              )}
            </div>
          ) : (
            <NewChatPicker
              profiles={all}
              viewed={current}
              machine={machine}
              listed={history.listed}
              now={now}
            />
          )}
          <ActiveFilters />
          {!pinned.length && !searching && !filtering && pinning && (
            <div className="portal-pin-shelf">
              <section aria-label={t.t('sidebar.pinned')} data-session-pin-drop="" {...pinDrag.target}>
                <Codicon name="pinned" />
                <div>
                  <span>{t.t('sidebar.pinned')}</span>
                  <small>{pinHint(t.locale)}</small>
                </div>
              </section>
            </div>
          )}
          {/* main: Pinned and Agents sit in one sections column (portal-sidebar-sections). */}
          <div className="portal-sidebar-sections" hidden={nothingFound}>
            {pinned.length > 0 && (
              <section
                aria-label={t.t('sidebar.pinned')}
                className="portal-section"
                data-open={searching || !pinnedFolded}
                data-pinning={pinning}
                data-session-pin-drop=""
                data-slot="pinned-section"
                {...pinDrag.target}
              >
                <SectionHeader
                  disabled={searching}
                  label={t.t('sidebar.pinned')}
                  onToggle={() => showSection(services, PINNED_OPEN, pinnedFolded)}
                  open={searching || !pinnedFolded}
                />
                {(searching || !pinnedFolded) && (
                  <div className="portal-section-scroll scroll-fade-y overflow-y-auto overscroll-contain">
                    {pinned.map(({ session, profile, reorder }) => (
                      <ChatRow
                        agent={agentLabels.get(profile) ?? agentName(profile)}
                        reorder={reorder}
                        key={rowKey(backends.connection, { profile, session })}
                        now={now}
                        profile={profile}
                        session={session}
                        t={t}
                      />
                    ))}
                  </div>
                )}
                <span aria-live="polite" className="sr-only" role="status" />
              </section>
            )}
            {!nothingFound && (
              <section
                aria-busy={pending}
                aria-label={t.t('simplifiedAgents.agents')}
                className="portal-section portal-chats-section"
                data-session-unpin-drop=""
                data-slot="agent-section"
              >
                <AgentHeader count={agents.length} searching={searching} />
                <GroupRows {...groups} />
                <div data-open={!collapsed} data-slot="gateway-group">
                  {(searching ? matched : agents).length > 0 && (
                    <div
                      aria-label={machine}
                      data-collapsed={collapsed ? 'true' : undefined}
                      data-slot="gateway-heading"
                      data-tone={status.online ? 'online' : 'offline'}
                      role="group"
                    >
                      <button
                        aria-disabled={searching ? true : undefined}
                        aria-expanded={!collapsed}
                        aria-label={toggleAgents}
                        className="portal-machine-row"
                        data-slot="row-button"
                        onClick={() => !searching && setMachineFolded(!machineFolded)}
                        type="button"
                      >
                        <span className="portal-machine-name">{machine}</span>
                        {collapsed && (
                          <span aria-hidden="true" className="portal-machine-count">
                            {t.t('features.settingsPages.gateway.agents', { count: matched.length })}
                          </span>
                        )}
                      </button>
                      <BackendMenu label={t.t('shell.gatewayMenu.deviceActions', { device: machine })} />
                      <Button
                        aria-label={`New agent: ${machine}`}
                        className="portal-section-action portal-device-add"
                        onClick={bots.startCreation}
                        size="icon-xs"
                        title={`New agent: ${machine}`}
                        variant="ghost"
                      >
                        <PixelIcon className="size-4" name="plus" />
                      </Button>
                      <button
                        aria-disabled={searching ? true : undefined}
                        aria-expanded={!collapsed}
                        aria-label={toggleAgents}
                        className="portal-device-caret"
                        onClick={() => !searching && setMachineFolded(!machineFolded)}
                        type="button"
                      >
                        <span
                          className="portal-caret-flip"
                          style={{ transform: collapsed ? 'scaleY(1)' : 'scaleY(-1)' }}
                        >
                          <PixelIcon name="chevron-down" />
                        </span>
                      </button>
                    </div>
                  )}
                  {!collapsed && (
                    <div className="portal-machine-agents-clip">
                      <div className="portal-machine-agents">
                        <>
                          {!searching && agents.length > 0 && !matched.length && (
                            <p className="portal-sidebar-empty" role="status">
                              {t.t('sidebar.noFilterMatches')}
                            </p>
                          )}
                          <AgentSections agents={matched} searching={searching}>
                            {(agent, order) => (
                              <AgentGroup
                                history={history}
                                agentOrder={order}
                                limit={limits.get(agent.name)}
                                current={current === agent.name}
                                touch={touch}
                                isHidden={hidden.has(key(agent.name))}
                                key={key(agent.name)}
                                machine={machine}
                                now={now}
                                openDraft={route.kind === 'new-chat' && agent.name === draft}
                                agent={agent}
                                search={search.byProfile.get(agent.name)}
                              />
                            )}
                          </AgentSections>
                        </>
                      </div>
                    </div>
                  )}
                </div>
                {!searching && tucked.length > 0 && <HiddenAgents profiles={tucked} machine={machine} />}
              </section>
            )}
          </div>
          {nothingFound && (
            <p className="portal-sidebar-empty" role="status">
              {t.t('sidebar.noMatch', { query: query.trim() })}
            </p>
          )}
          {announcement !== null && <p className="sr-only">{announcement}</p>}
        </div>
      </div>
    </Announce>
  )
}
