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
import { sessionTitle } from '../../sessions/title'
import { useOpenSession, useRowLive } from '../../sessions/open'
import type { Resource, ResourceState } from '../../core/latest'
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
  resource,
  openDraft,
  now,
  first,
  last,
}: {
  readonly first: boolean
  readonly last: boolean
  readonly profile: string
  readonly machine: string
  readonly resource: Resource<{ readonly sessions: readonly Session[] }>
  readonly openDraft: boolean
  readonly now: number
}) => {
  const { t } = useServices()
  const sessions = useStore(resource.state, rows).filter(session => !session.pinned)
  const all = useStore(resource.state, rows)
  const name = agentName(profile)
  const count = all.length
  const empty = count === 0 && !openDraft
  return (
    <div aria-label={`${name} · ${machine}`} className="portal-agent-group" role="group">
      <div className="portal-agent-card">
        <button aria-label={name} className="portal-agent-card-main" type="button">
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
          type="button"
        >
          <Codicon name="add" />
        </button>
        {!empty && (
          <button
            aria-expanded
            aria-label={`${t.t('common.collapse')}: ${name}`}
            className="portal-agent-card-toggle"
            type="button"
          >
            <Codicon name="chevron-down" />
          </button>
        )}
      </div>
      {!empty && (
        <div className="portal-agent-chats">
          {openDraft && (
            <div className="portal-chat-row" data-active="true">
              <button className="portal-chat-row-main" type="button">
                <span className="portal-chat-row-title portal-chat-row-draft">
                  {t.t('sidebar.row.untitledPlaceholder')}
                </span>
              </button>
            </div>
          )}
          {sessions.map(session => (
            <ChatRow agent={null} key={session.id} now={now} profile={profile} session={session} t={t} />
          ))}
          <span aria-live="polite" className="sr-only" role="status" />
        </div>
      )}
    </div>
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
  return (
    <Announce value={setAnnouncement}>
      <section className="portal-chats-panel">
        <div className="portal-chats-header">
          <span className="portal-chats-title">{t.t('simplifiedAgents.chats')}</span>
          <button aria-label={t.t('sidebar.filter.filters')} className="portal-icon-button" type="button">
            <Codicon name="filter" />
          </button>
          <button aria-label={t.t('sidebar.searchAria')} className="portal-icon-button" type="button">
            <Codicon name="search" />
          </button>
        </div>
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
        {pinned.length > 0 && (
          <section aria-label={t.t('sidebar.pinned')} className="portal-chats-section">
            <button aria-expanded className="portal-section-toggle" type="button">
              {t.t('sidebar.pinned')}
              <Codicon name="chevron-down" />
            </button>
            {pinned.map(({ session, profile }) => (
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
            <button
              aria-label={t.t('plugins.hermesBots.group.newTitle')}
              className="portal-icon-button"
              type="button"
            >
              <Codicon name="comment-discussion" />
            </button>
          </div>
          <div aria-label={machine} className="portal-machine-group" role="group">
            <div className="portal-machine-header">
              <button
                aria-expanded
                aria-label={`Collapse agents for ${machine}`}
                className="portal-machine-name"
                type="button"
              >
                {machine}
              </button>
              <button
                aria-label={t.t('shell.gatewayMenu.deviceActions', { device: machine })}
                className="portal-machine-details"
                type="button"
              />
              <span aria-live="polite" className="portal-machine-state">
                {t.t('connectors.connected')}
              </span>
              <button aria-label={`New agent: ${machine}`} className="portal-icon-button" type="button">
                <Codicon name="add" />
              </button>
              <button
                aria-expanded
                aria-label={`Collapse agents for ${machine}`}
                className="portal-icon-button"
                type="button"
              >
                <Codicon name="chevron-up" />
              </button>
            </div>
          </div>
          {profiles.map((profile, index) => (
            <AgentGroup
              first={index === 0}
              last={index === profiles.length - 1}
              key={profile.name}
              machine={machine}
              now={now}
              openDraft={route.kind === 'new-chat' && profile.name === draft}
              profile={profile.name}
              resource={services.sessions(profile.name)}
            />
          ))}
        </section>
        {announcement !== null && <p className="sr-only">{announcement}</p>}
      </section>
    </Announce>
  )
}
