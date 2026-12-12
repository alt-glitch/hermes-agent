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
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { SearchMore } from '../../sessions/search-more'
import type { SearchRow } from '../../sessions/search'
import { branchGroups, branchLabel, collapsedBranches, type BranchGroup } from '../../sessions/branches'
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
import { SessionCard, figures, highlighted } from '../../sessions/card'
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
import { Codicon } from '../../ui/icon'
import { rowAge } from '../../ui/time'
import './chats-panel.css'
import { AgentOrb } from '../../ui/agent-orb'

const MACHINE = 'settings.gateway.webappHostTitle'

/** How the app names a profile: the default profile is the agent "Hermes". */
export const agentName = (profile: string): string =>
  profile === 'default' ? 'Hermes' : profile.charAt(0).toUpperCase() + profile.slice(1)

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
  const { cards: card, details } = useStore(useServices().sessionView)
  const numbers = figures(session, details)
  const ownerName = agent ?? (details.includes('profile') && profile !== 'default' ? profile : null)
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
      aria-current={open.selected ? 'page' : undefined}
      className="portal-chat-row"
      {...reorder}
      draggable={pinnable || !!reorder}
      onDragStart={event => {
        reorder?.onDragStart(event)
        if (pinnable) pinDrag.start(event, { profile, session: session.id })
      }}
      onContextMenu={context.onContextMenu}
      data-selected={open.selected}
      data-unread={session.unread}
      data-card={card}
      data-state={live.state}
    >
      {(live.state !== 'idle' || session.unread) && (
        <span aria-hidden className="portal-chat-row-mark" data-state={live.state} />
      )}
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
          className="portal-chat-row-main"
          onClick={open.go}
          title={session.match?.snippet}
          type="button"
        >
          <span className="portal-chat-row-title" style={{ color }}>
            {card ? (
              <SessionCard row={session} title={title} profile={profile} />
            ) : (
              highlighted(title, session.match)
            )}
          </span>
        </button>
      </WorkerDetails>
      <span className="portal-chat-row-meta">
        {ownerName !== null && <span className="portal-chat-row-agent">{ownerName}</span>}
        {ownerName !== null && (numbers || details.includes('updated') || stateLabel) && (
          <span aria-hidden className="portal-chat-row-dot">
            ·
          </span>
        )}
        {numbers && <span className="session-figures">{numbers}</span>}
        {source && <SourceBadge source={source} open={open.go} />}
        {stateLabel === null ? (
          details.includes('updated') && (
            <time dateTime={new Date(session.last_active_at * 1000).toISOString()}>
              <span aria-hidden>{rowAge(t, now, session.last_active_at * 1000)}</span>
            </time>
          )
        ) : (
          <span aria-hidden className="portal-chat-row-state" data-state={live.state}>
            {stateLabel}
          </span>
        )}
      </span>
      <SessionMenu
        menu={context.menu}
        chat={{ profile, session: session.id }}
        className="portal-chat-row-actions"
        label={`${t.t('sidebar.row.sessionActions')}: ${title}`}
        row={session}
        title={title}
      >
        <Codicon name="ellipsis" />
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
    <div className="portal-chat-row" data-active="true">
      <button
        className="portal-chat-row-main"
        onClick={() => document.querySelector<HTMLElement>('[data-composer-input]')?.focus()}
        type="button"
      >
        <span className="portal-chat-row-title portal-chat-row-draft">
          {t.t('sidebar.row.untitledPlaceholder')}
        </span>
      </button>
    </div>
  ) : null
  const { entries: grouped, order } = useDivisions(rows, [profile], now)
  const fold = useChatWindow(profile, grouped, now, limit)
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set())
  let hidden = false
  const name = agent.display_name || agentName(profile)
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
      aria-label={`${name} · ${machine}`}
      aria-current={current || undefined}
      className="portal-agent-group"
      role="group"
    >
      <div
        ref={heading}
        data-active-agent={current ? '' : undefined}
        className="portal-agent-card"
        onContextMenu={contextMenu.onContextMenu}
      >
        <button
          {...agentOrder?.drag}
          aria-label={summary?.label ?? name}
          aria-busy={opening}
          className="portal-agent-card-main"
          disabled={opening}
          onClick={() => void bots.open(profile)}
          type="button"
        >
          <AgentOrb className="portal-agent-avatar" profile={profile} />
          <span className="portal-agent-card-text">
            <span className="portal-agent-card-name">{name}</span>
            <span className="portal-agent-card-count">{summary?.content ?? caption}</span>
          </span>
        </button>
        <AgentMenu
          className="portal-agent-card-action"
          order={agentOrder}
          newChat={touch ? start : undefined}
          hidden={isHidden}
          menu={contextMenu.menu}
          label={`${t.t('features.hiddenAgent.actions')}: ${name} · ${machine}`}
          agent={agent}
        >
          <Codicon name="ellipsis" />
        </AgentMenu>
        <button
          aria-label={`${t.t('features.hiddenAgent.newChat')}: ${name}`}
          className="portal-agent-card-action"
          onClick={start}
          type="button"
        >
          <Codicon name="add" />
        </button>
        {!empty && (
          <button
            aria-expanded={searching || !folded}
            aria-label={`${t.t(searching || !folded ? 'common.collapse' : 'common.expand')}: ${name}`}
            className="portal-agent-card-toggle"
            disabled={searching}
            onClick={() =>
              expandSidebarRow(services, agentKey(services.backends.connection, profile), folded)
            }
            type="button"
          >
            <Codicon name={searching || !folded ? 'chevron-down' : 'chevron-right'} />
          </button>
        )}
      </div>
      {(!searching || !empty) && (searching || !folded) && (
        <div className="portal-agent-chats">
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
              {fold.entries.map(entry => {
                if (entry.kind === 'row')
                  return hidden ? null : (
                    <BranchRows
                      key={entry.item.session.id}
                      group={entry}
                      now={now}
                      reorder={order(entry.item, fold.shown)}
                    />
                  )
                hidden = closed.has(entry.key)
                return (
                  <button
                    type="button"
                    className="portal-section-toggle"
                    aria-expanded={!hidden}
                    key={'group:' + entry.key}
                    onClick={() =>
                      setClosed(previous => {
                        const next = new Set(previous)
                        if (!next.delete(entry.key)) next.add(entry.key)
                        return next
                      })
                    }
                  >
                    {entry.label}
                    <Codicon name={hidden ? 'chevron-right' : 'chevron-down'} />
                  </button>
                )
              })}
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
  const scope = profileScope(
    all.map(profile => profile.name),
    null,
    filter,
  )
  const profiles = all.filter(profile => scope.includes(profile.name))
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
  const [announcement, setAnnouncement] = useState<string | null>(null)
  const { bots, newChat, draftProfile, pinDrag } = useCommands()
  const pinning = useStore(pinDrag.active)
  const filtering = useStore(services.sessionView, filters => filters.archived || !!filters.status.length)
  const draft = useStore(draftProfile) ?? home
  const current = route.kind === 'session' ? (route.owner?.profile ?? home) : draft
  const { panel, limits } = useChatLimits(current)
  const touch = useTouchActions()
  const split = useRef<HTMLDivElement>(null)
  const searchToggle = useRef<HTMLButtonElement>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const searching = query.trim() !== ''
  const pinnedFolded = useStore(services.prefs, prefs => prefs[PINNED_OPEN] === 'false')
  const hidden = hiddenAgents(useStore(services.prefs, prefs => prefs[HIDDEN]))
  const sorted = profiles.toSorted(
    (a, b) =>
      (a.display_name || agentName(a.name)).localeCompare(b.display_name || agentName(b.name)) ||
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
    const label = agent.display_name || agentName(agent.name)
    // A partial search can still have older results or a retry to offer.
    return !!result?.matches.length || !!result?.more || label.toLowerCase().includes(needle)
  })
  const pending =
    searching && (search.pending || history.pending || groups.pending || roster.status === 'loading')
  const nothingFound = searching && roster.status === 'ready' && !pending && !matched.length && groups.empty
  const [machineFolded, setMachineFolded] = useState(false)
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
      <section ref={panel} data-tour="sessions-sidebar" className="portal-chats-panel">
        <div className="portal-chats-header">
          <span className="portal-chats-title">{t.t('simplifiedAgents.chats')}</span>
          <FilterMenu className="portal-icon-button" hasMessaging={messaging}>
            <Codicon name="filter" />
          </FilterMenu>
          <button
            ref={searchToggle}
            data-open-chat-search
            aria-expanded={searchOpen}
            aria-label={t.t('sidebar.searchAria')}
            className="portal-icon-button"
            onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
            type="button"
          >
            <Codicon name="search" />
          </button>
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
          <div className="portal-new-chat" ref={split}>
            <button
              aria-label={t.t('sidebar.nav.new-session')}
              data-tour="sidebar-nav-new-session"
              className="portal-new-chat-main"
              onClick={() => newChat()}
              type="button"
            >
              <Codicon name="comment" />
              <span>{t.t('sidebar.nav.new-session')}</span>
              <kbd aria-hidden>CTRL</kbd>
              <kbd aria-hidden>N</kbd>
            </button>
            <NewChatPicker agentName={agentName} anchor={split} />
          </div>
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
        {pinned.length > 0 && (
          <section
            aria-label={t.t('sidebar.pinned')}
            className="portal-chats-section"
            data-session-pin-drop=""
            data-pinning={pinning}
            {...pinDrag.target}
          >
            <button
              aria-expanded={searching || !pinnedFolded}
              disabled={searching}
              className="portal-section-toggle"
              onClick={() => showSection(services, PINNED_OPEN, pinnedFolded)}
              type="button"
            >
              {t.t('sidebar.pinned')}
              <Codicon name="chevron-down" />
            </button>
            {(pinnedFolded && !searching ? [] : pinned).map(({ session, profile, reorder }) => (
              <ChatRow
                agent={agentName(profile)}
                reorder={reorder}
                key={rowKey(backends.connection, { profile, session })}
                now={now}
                profile={profile}
                session={session}
                t={t}
              />
            ))}
            <span aria-live="polite" className="sr-only" role="status" />
          </section>
        )}
        {nothingFound ? (
          <p className="portal-sidebar-empty" role="status">
            {t.t('sidebar.noMatch', { query: query.trim() })}
          </p>
        ) : (
          <section
            aria-label={t.t('simplifiedAgents.agents')}
            className="portal-chats-section"
            aria-busy={pending}
          >
            <div className="portal-section-header">
              <span>{t.t('simplifiedAgents.agents')}</span>
              {!searching && (
                <button
                  aria-label={t.t('plugins.hermesBots.group.newTitle')}
                  className="portal-icon-button group-create"
                  onClick={() => bots.group()}
                  type="button"
                >
                  <Codicon name="comment-discussion" />
                </button>
              )}
            </div>
            <GroupRows {...groups} />
            {(searching ? matched : agents).length > 0 && (
              <div aria-label={machine} className="portal-machine-group" role="group">
                <div className="portal-machine-header">
                  <button
                    aria-expanded={!collapsed}
                    aria-label={toggleAgents}
                    className="portal-machine-name"
                    title={machine}
                    disabled={searching}
                    onClick={() => setMachineFolded(!machineFolded)}
                    type="button"
                  >
                    <span>{machine}</span>
                    {collapsed && (
                      <small>{t.t('features.settingsPages.gateway.agents', { count: matched.length })}</small>
                    )}
                  </button>
                  <button
                    aria-label={t.t('shell.gatewayMenu.deviceActions', { device: machine })}
                    className="portal-machine-details portal-icon-button"
                    onClick={() =>
                      services.navigate({ kind: 'page', page: 'settings', query: { tab: 'gateway' } })
                    }
                    type="button"
                  >
                    <Codicon name="ellipsis" />
                  </button>
                  <BackendMenu />
                  <button
                    aria-label={`New agent: ${machine}`}
                    className="portal-icon-button"
                    onClick={bots.startCreation}
                    type="button"
                  >
                    <Codicon name="add" />
                  </button>
                  <button
                    aria-expanded={!collapsed}
                    aria-label={toggleAgents}
                    className="portal-icon-button"
                    disabled={searching}
                    onClick={() => setMachineFolded(!machineFolded)}
                    type="button"
                  >
                    <Codicon name={collapsed ? 'chevron-down' : 'chevron-up'} />
                  </button>
                </div>
              </div>
            )}
            {!collapsed && (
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
            )}
            {!searching && tucked.length > 0 && <HiddenAgents profiles={tucked} machine={machine} />}
          </section>
        )}
        {announcement !== null && <p className="sr-only">{announcement}</p>}
      </section>
    </Announce>
  )
}
