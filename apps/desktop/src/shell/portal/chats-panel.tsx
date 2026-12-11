/**
 * The portal shell's chat list beside the rail: pinned chats, then every agent (profile) on each
 * machine with its chats. Rows come from each profile's `sessions.list`; the open chat (a new chat
 * not yet sent counts) is shown under its agent.
 */

import type { Session } from '@hermes/wire'
import { createContext, useContext, useEffect, useReducer, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { useSessionSearch, type Found } from '../../sessions/search'
import { useListed } from '../../sessions/listed'
import { showsState } from '../../sessions/view'
import { FilterMenu } from '../../menus/filter-menu'
import { sessionTitle } from '../../sessions/title'
import { useOpenSession, useRowLive } from '../../sessions/open'
import type { ResourceState } from '../../core/latest'
import type { Translator } from '../../i18n/load'
import { SessionMenu } from '../../menus/session-menu'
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

const rows = (state: ResourceState<{ readonly sessions: readonly Session[] }>): readonly Session[] =>
  state.value?.sessions ?? NONE

/** Where a row says what the list's live region announces (one polite region per list). */
const Announce = createContext<(text: string) => void>(() => undefined)

const ChatRow = ({
  session,
  profile,
  agent,
  now,
  t,
}: {
  readonly session: Session
  readonly profile: string
  readonly agent: string | null
  readonly now: number
  readonly t: Translator
}) => {
  const open = useOpenSession(profile, session.id)
  const live = useRowLive(profile, session.id)
  const shown = useStore(useServices().sessionView, view => showsState(view, live.state))
  const announce = useContext(Announce)
  const stored = sessionTitle(session)
  const title = session.title?.trim() || session.preview.trim() ? stored : (live.name ?? stored)
  // HADESK-284 in main: the list announces a chat that starts waiting on the user, once.
  const previous = useRef(live.state)
  useEffect(() => {
    if (previous.current !== live.state && live.state === 'needs-input')
      announce(`${title}: ${t.t('sidebar.row.needsInput')}`)
    previous.current = live.state
  }, [announce, live.state, t, title])
  if (!shown) return null
  const stateLabel =
    live.state === 'working'
      ? t.t('sidebar.row.statusWorking')
      : live.state === 'needs-input'
        ? t.t('sidebar.row.statusNeedsInput')
        : null
  return (
    <div
      aria-current={open.selected ? 'page' : undefined}
      className="portal-chat-row"
      data-selected={open.selected}
      data-state={live.state}
    >
      {live.state !== 'idle' && <span aria-hidden className="portal-chat-row-mark" data-state={live.state} />}
      <button
        aria-label={
          live.state === 'idle'
            ? undefined
            : `${title}, ${live.state === 'working' ? stateLabel : t.t('sidebar.row.needsInput')}`
        }
        className="portal-chat-row-main"
        onClick={open.go}
        type="button"
      >
        <span className="portal-chat-row-title">{title}</span>
      </button>
      <span className="portal-chat-row-meta">
        {agent !== null && <span className="portal-chat-row-agent">{agent}</span>}
        {agent !== null && (
          <span aria-hidden className="portal-chat-row-dot">
            ·
          </span>
        )}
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
      <SessionMenu
        chat={{ profile, session: session.id }}
        className="portal-chat-row-actions"
        label={`${t.t('sidebar.row.sessionActions')}: ${title}`}
        pinned={session.pinned}
        title={title}
      >
        <Codicon name="ellipsis" />
      </SessionMenu>
    </div>
  )
}

const AgentGroup = ({
  profile,
  machine,
  openDraft,
  now,
  first,
  last,
  found,
}: {
  readonly first: boolean
  readonly last: boolean
  readonly profile: string
  readonly machine: string
  readonly openDraft: boolean
  readonly now: number
  /** While searching: this agent's chats the search found (the group hides when there are none). */
  readonly found: readonly Session[] | null
}) => {
  const { t } = useServices()
  const { newChat } = useCommands()
  const [folded, setFolded] = useState(false)
  const listed = useListed(profile)
  const searching = found !== null
  const sessions = found ?? listed.filter(session => !session.pinned)
  const name = agentName(profile)
  const count = found?.length ?? listed.length
  const empty = count === 0 && (searching || !openDraft)
  if (searching && empty) return null
  return (
    <div aria-label={`${name} · ${machine}`} className="portal-agent-group" role="group">
      <div className="portal-agent-card">
        <button
          aria-label={name}
          className="portal-agent-card-main"
          onClick={() => setFolded(!folded)}
          type="button"
        >
          <AgentOrb className="portal-agent-avatar" profile={profile} />
          <span className="portal-agent-card-text">
            <span className="portal-agent-card-name">{name}</span>
            <span className="portal-agent-card-count">
              {empty ? t.t('simplifiedAgents.noChats') : t.t('simplifiedAgents.chatCount', { count })}
            </span>
          </span>
        </button>
        <AgentMenu
          className="portal-agent-card-action"
          first={first}
          label={`${t.t('features.hiddenAgent.actions')}: ${name} · ${machine}`}
          last={last}
          profile={profile}
        >
          <Codicon name="ellipsis" />
        </AgentMenu>
        <button
          aria-label={`${t.t('features.hiddenAgent.newChat')}: ${name}`}
          className="portal-agent-card-action"
          onClick={() => newChat(profile)}
          type="button"
        >
          <Codicon name="add" />
        </button>
        {!empty && (
          <button
            aria-expanded={!folded}
            aria-label={`${t.t('common.collapse')}: ${name}`}
            className="portal-agent-card-toggle"
            disabled={searching}
            onClick={() => setFolded(!folded)}
            type="button"
          >
            <Codicon name="chevron-down" />
          </button>
        )}
      </div>
      {!empty && (searching || !folded) && (
        <div className="portal-agent-chats">
          {openDraft && !searching && (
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
          )}
          {sessions.map(session => (
            <ChatRow agent={null} key={session.id} now={now} profile={profile} session={session} t={t} />
          ))}
          {!searching && <span aria-live="polite" className="sr-only" role="status" />}
        </div>
      )}
    </div>
  )
}

/** Every profile's loaded chats, for the search's instant matches; re-read when a list changes. */
const useLoaded = (profiles: readonly string[]): readonly Found[] => {
  const services = useServices()
  const [, changed] = useReducer((n: number) => n + 1, 0)
  const key = profiles.join('\n')
  useEffect(() => {
    const stops = key.split('\n').map(profile => services.sessions(profile).state.subscribe(changed))
    changed()
    return () => stops.forEach(stop => stop())
  }, [key, services])
  return profiles.flatMap(profile =>
    rows(services.sessions(profile).state.get()).map(session => ({ profile, session })),
  )
}

/** Every profile's pinned chats, re-read whenever any profile's list changes. */
const usePinned = (profiles: readonly string[]): readonly { session: Session; profile: string }[] => {
  const services = useServices()
  const [, changed] = useReducer((n: number) => n + 1, 0)
  const key = profiles.join('\n')
  useEffect(() => {
    const stops = key.split('\n').map(profile => services.sessions(profile).state.subscribe(changed))
    // A list may have loaded between the render and this subscription.
    changed()
    return () => stops.forEach(stop => stop())
  }, [key, services])
  return profiles.flatMap(profile =>
    rows(services.sessions(profile).state.get())
      .filter(session => session.pinned)
      .map(session => ({ session, profile })),
  )
}

export const ChatsPanel = ({ now }: { readonly now: number }) => {
  const services = useServices()
  const { t, backends } = services
  const profiles = useStore(services.profiles.state, state => state.value?.profiles ?? NONE)
  const route = useStore(services.route)
  const machine = t.t(MACHINE)
  const home = backends.home()
  const pinned = usePinned(profiles.map(profile => profile.name))
  const [announcement, setAnnouncement] = useState<string | null>(null)
  const { newChat, draftProfile } = useCommands()
  const draft = useStore(draftProfile) ?? home
  const split = useRef<HTMLDivElement>(null)
  const names = profiles.map(profile => profile.name)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const loaded = useLoaded(names)
  const search = useSessionSearch(names, loaded, query)
  const searching = query.trim() !== ''
  const foundFor = (profile: string): readonly Session[] | null =>
    searching ? search.rows.filter(found => found.profile === profile).map(found => found.session) : null
  const [pinnedFolded, setPinnedFolded] = useState(false)
  const [machineFolded, setMachineFolded] = useState(false)
  const closeSearch = (): void => {
    setQuery('')
    setSearchOpen(false)
  }
  return (
    <Announce value={setAnnouncement}>
      <section className="portal-chats-panel">
        <div className="portal-chats-header">
          <span className="portal-chats-title">{t.t('simplifiedAgents.chats')}</span>
          <FilterMenu className="portal-icon-button">
            <Codicon name="filter" />
          </FilterMenu>
          <button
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
                if (event.key !== 'Escape') return
                event.preventDefault()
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
                onClick={() => setQuery('')}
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
        {pinned.length > 0 && !searching && (
          <section aria-label={t.t('sidebar.pinned')} className="portal-chats-section">
            <button
              aria-expanded={!pinnedFolded}
              className="portal-section-toggle"
              onClick={() => setPinnedFolded(!pinnedFolded)}
              type="button"
            >
              {t.t('sidebar.pinned')}
              <Codicon name="chevron-down" />
            </button>
            {(pinnedFolded ? [] : pinned).map(({ session, profile }) => (
              <ChatRow
                agent={agentName(profile)}
                key={session.id}
                now={now}
                profile={profile}
                session={session}
                t={t}
              />
            ))}
            <span aria-live="polite" className="sr-only" role="status" />
          </section>
        )}
        <section aria-label={t.t('simplifiedAgents.agents')} className="portal-chats-section">
          <div className="portal-section-header">
            <span>{t.t('simplifiedAgents.agents')}</span>
            {!searching && (
              // Group chats are Bot Mode's (not built): drawn disabled.
              <button
                aria-label={t.t('plugins.hermesBots.group.newTitle')}
                className="portal-icon-button"
                disabled
                type="button"
              >
                <Codicon name="comment-discussion" />
              </button>
            )}
          </div>
          <div aria-label={machine} className="portal-machine-group" role="group">
            <div className="portal-machine-header">
              <button
                aria-expanded={!machineFolded}
                aria-label={`Collapse agents for ${machine}`}
                className="portal-machine-name"
                disabled={searching}
                onClick={() => setMachineFolded(!machineFolded)}
                type="button"
              >
                {machine}
              </button>
              <button
                aria-label={t.t('shell.gatewayMenu.deviceActions', { device: machine })}
                className="portal-machine-details"
                disabled
                type="button"
              />
              <span aria-live="polite" className="portal-machine-state">
                {t.t('connectors.connected')}
              </span>
              <button
                aria-label={`New agent: ${machine}`}
                className="portal-icon-button"
                onClick={() => services.navigate({ kind: 'page', page: 'profiles', query: {} })}
                type="button"
              >
                <Codicon name="add" />
              </button>
              <button
                aria-expanded={!machineFolded}
                aria-label={`Collapse agents for ${machine}`}
                className="portal-icon-button"
                disabled={searching}
                onClick={() => setMachineFolded(!machineFolded)}
                type="button"
              >
                <Codicon name="chevron-up" />
              </button>
            </div>
          </div>
          {(machineFolded && !searching ? NONE : profiles).map((profile, index) => (
            <AgentGroup
              first={index === 0}
              last={index === profiles.length - 1}
              key={profile.name}
              machine={machine}
              now={now}
              openDraft={route.kind === 'new-chat' && profile.name === draft}
              profile={profile.name}
              found={foundFor(profile.name)}
            />
          ))}
        </section>
        {announcement !== null && <p className="sr-only">{announcement}</p>}
      </section>
    </Announce>
  )
}
