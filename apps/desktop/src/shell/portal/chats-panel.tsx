/**
 * The portal shell's chat list beside the rail: pinned chats, then every agent (profile) on each
 * machine with its chats. Rows come from each profile's `sessions.list`; the open chat (a new chat
 * not yet sent counts) is shown under its agent.
 */

import { useDeferredValue, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { machineLabel, useGateways } from '../../gateways/use-gateways'
import { BackendMenu } from '../../menus/backend-menu'
import { useMachineStatus } from '../../gateways/machine-status'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { AgentHeader } from './agent-header'
import { SectionHeader } from './section-header'
import { HiddenAgents } from './hidden-agents'
import { agentKey, hiddenAgents, HIDDEN, PINNED_OPEN, showSection } from '../../sessions/agent-list'
import { AgentSections } from './agent-sections'
import { useTouchActions } from './agent-controls'
import { useChatLimits } from './chat-window'
import { usePinOrder } from '../../sessions/order'
import '../../sessions/order.css'
import { SourceDirectory, useSources } from '../../messaging/source-directory'
import { messagingSource } from '../../messaging/sources'
import { GroupRows, useGroupRows } from '../../bots/group-rows'
import { profileScope, rowKey } from '../../sessions/every-profile'
import { pinHint } from '../../sessions/pinned'
import { useListed } from '../../sessions/listed'
import { ActiveFilters, FilterMenu } from '../../menus/filter-menu'
import { useSidebarSearch } from '../../sessions/sidebar-search'
import { useCommands } from '../../commands/commands'
import { NewChatPicker } from '../../menus/new-chat-picker'
import { markLoadedRead } from '../../menus/session-actions'
import { Button, buttonVariants } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Codicon } from '../../ui/icon'
import { PixelIcon } from '../../ui/pixel-icon'
import './chats-panel.css'
import { AgentGroup } from './agent-group'
import { Announce, ChatRow } from './chat-row'
import './portal-sidebar.css'
import './portal-sidebar-indicators.css'
import { agentName } from '../../profiles/label'

/** Where a row says what the list's live region announces (one polite region per list). */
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
  const machine = machineLabel(view, view?.active ?? 'local', key => t.t(key))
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
  const touch = useTouchActions()
  const searchToggle = useRef<HTMLButtonElement>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  // The list follows the typed text a render behind: a keystroke draws the box at once, and the
  // results (thousands of chats filtered, rows mounted) render in a transition the next key interrupts.
  const typed = useDeferredValue(query)
  const searching = typed.trim() !== ''
  const { panel, limits } = useChatLimits(current, searching)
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
  const groups = useGroupRows(typed)
  const search = useSidebarSearch(names, history.listed, typed)
  const pinned = usePinOrder(
    searching
      ? [...search.byProfile.values()].flatMap(result =>
          result.matches.filter(({ session }) => session.pinned && !session.archived),
        )
      : history.pinned.filter(row => !hidden.has(key(row.profile))),
    searching,
  )
  const needle = typed.trim().toLowerCase()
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
        className="portal-sidebar portal-chats-panel flex h-full w-full flex-col bg-sidebar text-sidebar-foreground"
        data-slot="sidebar"
        data-tour="sessions-sidebar"
      >
        <div
          className="portal-sidebar-content flex min-h-0 flex-1 flex-col gap-2 overflow-hidden"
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
                {/* main's FadeScroll portal-section-scroll: the agents scroll under a heading, New chat and
                    the sections above them that stay put (the windowed rows, the chat limits and the
                    reveal measure this element). */}
                <div
                  ref={panel}
                  className="portal-section-scroll scroll-fade-y overflow-x-hidden overflow-y-auto"
                  data-slot="sidebar-scroll"
                >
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
                </div>
              </section>
            )}
          </div>
          {nothingFound && (
            <p className="portal-sidebar-empty" role="status">
              {t.t('sidebar.noMatch', { query: typed.trim() })}
            </p>
          )}
          {announcement !== null && <p className="sr-only">{announcement}</p>}
        </div>
      </div>
    </Announce>
  )
}
