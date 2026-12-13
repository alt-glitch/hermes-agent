/** One agent in the Chats panel (main `portal-agent-groups.tsx` agent-group): its card and its chats. */

import type { Profile } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { SearchMore } from '../../sessions/search-more'
import { branchGroups } from '../../sessions/branches'
import { agentKey, expandedAgent, expandSidebarRow } from '../../sessions/agent-list'
import { useNewAgentChat, useRevealAgent } from './agent-controls'
import { useChatWindow } from './chat-window'
import { AgentScreen } from './agent-screen'
import { useProjectOrder, type SidebarOrder } from '../../sessions/order'
import '../../sessions/order.css'
import { useDivisions } from '../../sessions/grouped'
import { fileProjects } from '../../sessions/project-groups'
import { useProjectCounts } from '../../sessions/project-pages'
import { ProjectRow } from './project-row'
import { useLiveSummary } from './live-summary'
import { ListMore } from '../../sessions/list-more'
import type { useListed } from '../../sessions/listed'
import { type SidebarSearch } from '../../sessions/sidebar-search'
import { useRowMenu } from '../../menus/menu'
import { useCommands } from '../../commands/commands'
import { AgentMenu } from '../../menus/agent-menu'
import { Button, buttonVariants } from '../../ui/button'
import { cn } from '../../ui/cn'
import { PixelIcon } from '../../ui/pixel-icon'
import './chats-panel.css'
import './portal-sidebar.css'
import './portal-sidebar-indicators.css'
import { agentName } from '../../profiles/label'
import { AgentOrb } from '../../ui/agent-orb'

import { BranchRows } from './chat-row'
import { ChatRows } from './windowed-rows'

/** main's NEW_SESSION_DRAFT_ID (provisional-chats.ts). */
const NEW_SESSION_DRAFT_KEY = '__hermes-new-session-draft__'

export const AgentGroup = ({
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
    // main's provisional row carries a session key like a stored chat's, so the agent's list (which
    // main's CSS hides while it holds no chat or project) shows it.
    <div
      aria-current="page"
      className="portal-session-row"
      data-provisional="true"
      data-session-key={NEW_SESSION_DRAFT_KEY}
    >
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
  const loose = fold.entries.filter(entry => entry.kind === 'row')
  const found = searching
    ? [
        ...branchGroups(
          rows,
          status.length ? NONE : (context.get(null) ?? NONE).map(session => ({ profile, session })),
        ).values(),
      ]
    : []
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
      {/* main: an agent's live Screen is a row that stands without chats, so it shows on an agent
          with nothing else under it. */}
      {empty && !searching && !folded && <AgentScreen profile={profile} alone />}
      {!empty && (searching || !folded) && (
        <div className="portal-agent-body-clip portal-agent-chats">
          {/* main's screen row stands before the chats list, a list of its own that shows without chats. */}
          {!searching && <AgentScreen profile={profile} />}
          <div className="portal-agent-sessions">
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
              <ChatRows
                items={found}
                keyOf={group => group.item.session.id}
                row={group => <BranchRows key={group.item.session.id} group={group} now={now} searching />}
              />
            ) : (
              <div data-loose-chats={profile} data-groups={fold.count} data-more={more}>
                <ChatRows
                  items={loose}
                  keyOf={entry => entry.item.session.id}
                  row={entry => (
                    <BranchRows
                      key={entry.item.session.id}
                      group={entry}
                      now={now}
                      reorder={order(entry.item, fold.shown)}
                    />
                  )}
                />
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
