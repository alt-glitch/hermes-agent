/**
 * The classic shell's sidebar: Sessions and Bots tabs, the destination list, session search, the
 * pinned and dated session lists, and the profile rail at the foot.
 */

import type { Session } from '@hermes/wire'
import { IconSearch } from '@tabler/icons-react'
import { useState } from 'react'

import { profileTint } from '../../profiles/appearance'
import { BotRoster } from '../../bots/roster'
import { useProfileRail } from '../../panes/visibility'
import { useCommands } from '../../commands/commands'
import { InboxBadge, useHasInbox } from '../../inbox/context'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { useOpenSession, useRowLive, useShown } from '../../sessions/open'
import { ListMore } from '../../sessions/list-more'
import { useListed } from '../../sessions/listed'
import { useSessionColor } from '../../sessions/appearance'
import { FilterMenu } from '../../menus/filter-menu'
import { useSessionSearch, type SearchRow } from '../../sessions/search'
import { SearchMore } from '../../sessions/search-more'
import { sessionTitle } from '../../sessions/title'
import type { OrderHandlers } from '../../sessions/order'
import '../../sessions/order.css'
import { useDivisions } from '../../sessions/grouped'
import { useEveryProfileSessions, rowKey, profileScope } from '../../sessions/every-profile'
import { SessionCard, figures, highlighted } from '../../sessions/card'
import { BranchMarker } from '../../sessions/branch-marker'
import { SessionMenu } from '../../menus/session-menu'
import { useRowMenu } from '../../menus/menu'
import { Codicon } from '../../ui/icon'
import { rowAge } from '../../ui/time'
import './sidebar.css'

const NAV = [
  { id: 'capabilities', key: 'sidebar.nav.capabilities', icon: 'symbol-misc' },
  { id: 'messaging', key: 'sidebar.nav.messaging', icon: 'comment' },
  { id: 'inbox', key: 'sidebar.nav.inbox', icon: 'inbox' },
  { id: 'artifacts', key: 'sidebar.nav.artifacts', icon: 'files' },
  { id: 'cron', key: 'sidebar.nav.cron', icon: 'watch' },
] as const

const SessionRow = ({
  session,
  parent,
  now,
  reorder,
  showOwner = false,
  profile,
}: {
  readonly session: SearchRow
  readonly parent?: Session | undefined
  readonly now: number
  readonly reorder?: OrderHandlers | undefined
  readonly showOwner?: boolean
  /** The profile whose server holds the chat. */
  readonly profile: string
}) => {
  const { t, sessionView } = useServices()
  const { cards: card, details } = useStore(sessionView)
  const numbers = figures(session, details)
  const title = sessionTitle(session)
  const open = useOpenSession(profile, session)
  const live = useRowLive(profile, session.id)
  const shown = useShown(profile, session, live.state)
  const color = useSessionColor(profile, session)
  const context = useRowMenu()
  if (!shown) return null
  return (
    <div
      aria-current={open.selected ? 'page' : undefined}
      className="classic-session-row"
      {...reorder}
      onContextMenu={context.onContextMenu}
      data-selected={open.selected}
      data-unread={session.unread}
      data-card={card}
    >
      {reorder && (
        <span aria-hidden className="classic-session-grip">
          <Codicon name="gripper" />
        </span>
      )}
      <span aria-hidden className="classic-session-dot" />
      <BranchMarker profile={profile} session={session} parent={parent} />
      <button
        className="classic-session-title"
        style={{ color }}
        onClick={open.go}
        type="button"
        title={session.match?.snippet}
      >
        {card ? (
          <SessionCard row={session} profile={profile} title={title} />
        ) : (
          highlighted(title, session.match)
        )}
      </button>
      {(showOwner || (details.includes('profile') && profile !== 'default')) && !card && (
        <span className="classic-session-owner">{profile}</span>
      )}
      {numbers && <span className="session-figures">{numbers}</span>}
      {details.includes('updated') && (
        <time
          className="classic-session-age"
          dateTime={new Date(session.last_active_at * 1000).toISOString()}
        >
          {rowAge(t, now, session.last_active_at * 1000)}
        </time>
      )}
      <SessionMenu
        menu={context.menu}
        chat={{ profile, session: session.id }}
        className="classic-session-actions"
        label={t.t('sidebar.row.sessionActions')}
        row={session}
        title={title}
      >
        <Codicon name="ellipsis" />
      </SessionMenu>
    </div>
  )
}

/** Search each visible profile against its own index and continuation cursor. */
const Results = ({
  now,
  query,
  profile,
  multi,
}: {
  readonly now: number
  readonly query: string
  readonly profile: string
  readonly multi: boolean
}) => {
  const { t } = useServices()
  const sessions = useListed(profile)
  const search = useSessionSearch(profile, sessions, query)
  const [folded, setFolded] = useState(false)
  return (
    <div className="classic-section">
      <button
        aria-expanded={!folded}
        onClick={() => setFolded(!folded)}
        className="classic-section-title"
        type="button"
      >
        <Codicon name="search" />
        {t.t('sidebar.results')}
        {multi ? ' · ' + profile : ''}
      </button>
      {!folded && (
        <>
          {search.rows.map(session => (
            <SessionRow key={session.id} now={now} profile={profile} session={session} />
          ))}
          <SearchMore search={search} />
        </>
      )}
    </div>
  )
}

const Sessions = ({
  now,
  profiles,
  scoped,
}: {
  readonly now: number
  readonly profiles: readonly string[]
  readonly scoped: boolean
}) => {
  const { t, backends, workspace } = useServices()
  const { newChat } = useCommands()
  const sessions = useEveryProfileSessions(profiles)
  const pinned = sessions.filter(row => row.session.pinned)
  const rest = sessions.filter(row => !row.session.pinned)
  const { entries: grouped, order } = useDivisions(rest, profiles, now)
  const multi = profiles.length > 1
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set())
  const fold = (id: string): void =>
    setFolded(current => {
      const next = new Set(current)
      if (!next.delete(id)) next.add(id)
      return next
    })
  // Rows under a folded date divider stay out until it opens again.
  let hiddenBucket = false
  return (
    <div className="classic-sessions">
      {pinned.length > 0 && (
        <div className="classic-section">
          <button
            aria-expanded={!folded.has('pinned')}
            className="classic-section-title"
            onClick={() => fold('pinned')}
            type="button"
          >
            <Codicon name="pinned" />
            {t.t('sidebar.pinned')}
          </button>
          {(folded.has('pinned') ? [] : pinned).map(row => (
            <SessionRow
              key={rowKey(backends.connection, row)}
              now={now}
              profile={row.profile}
              showOwner={multi}

              session={row.session}
            />
          ))}
        </div>
      )}
      <div className="classic-section">
        <div className="classic-section-header">
          <button
            aria-expanded={!folded.has('sessions')}
            className="classic-section-title"
            onClick={() => fold('sessions')}
            type="button"
          >
            <Codicon name="list-flat" />
            {t.t('sidebar.sessions')}
          </button>
          <button
            aria-label={t.t('sidebar.nav.new-session')}
            className="classic-section-tool"
            onClick={() => newChat()}
            type="button"
          >
            <Codicon name="add" />
          </button>
          <FilterMenu scoped={scoped} className="classic-section-tool">
            <Codicon name="filter" />
          </FilterMenu>
        </div>
        {(folded.has('sessions') ? [] : grouped).map(row => {
          if (row.kind === 'row')
            return hiddenBucket
              ? null
              : [row.item, ...row.branches].map(child => (
                  <SessionRow
                    key={rowKey(backends.connection, child)}
                    now={now}
                    profile={child.profile}
                    showOwner={multi}
                    reorder={child === row.item ? order(child) : undefined}
                    parent={row.item.session}
                    session={child.session}
                  />
                ))
          hiddenBucket = folded.has(row.key)
          return (
            <div className="classic-divider" key={row.key}>
              <button
                aria-expanded={!hiddenBucket}
                aria-label={`Hide ${row.label} sessions`}
                className="classic-divider-label"
                onClick={() => fold(row.key)}
                type="button"
              >
                {row.label}
              </button>
              <button
                aria-label={t.t('sidebar.nav.new-session')}
                className="classic-section-tool"
                onClick={() =>
                  row.directory && row.profile
                    ? workspace.tabs.startIn(row.profile, row.directory)
                    : newChat(row.profile)
                }
                type="button"
              >
                <Codicon name="add" />
              </button>
            </div>
          )
        })}
        {!folded.has('sessions') &&
          profiles.map(profile => <ListMore key={profile} profile={profile} multi={multi} />)}
        <span aria-live="polite" className="sr-only" role="status" />
      </div>
    </div>
  )
}

const ProfileRail = ({
  selected,
  onSelect,
}: {
  /** The profile whose chats the list shows; null: every profile (main's "Show all profiles"). */
  readonly selected: string | null
  readonly onSelect: (profile: string | null) => void
}) => {
  const { t, profiles, backends, navigate, prefs } = useServices()
  const { run } = useCommands()
  const colors = useStore(prefs)
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const others = list.filter(profile => profile.name !== backends.home())
  return (
    <div aria-label={t.t('profiles.title')} className="classic-profile-rail" role="group">
      <button
        aria-label={t.t('profiles.showAllProfiles')}
        aria-pressed={selected === null}
        className="classic-profile-chip"
        onClick={() => onSelect(null)}
        type="button"
      >
        <Codicon name="home" />
      </button>
      {others.map(profile => (
        <button
          aria-label={profile.name.charAt(0).toUpperCase() + profile.name.slice(1)}
          aria-pressed={selected === profile.name}
          className="classic-profile-chip"
          key={profile.name}
          style={{ color: profileTint(colors, profile.name) ?? undefined }}
          onClick={() => onSelect(profile.name)}
          type="button"
        >
          {profile.name.charAt(0).toUpperCase()}
        </button>
      ))}
      <span aria-live="polite" className="sr-only" role="status" />
      <span className="classic-profile-spacer" />
      <button
        aria-label={t.t('profiles.newProfile')}
        className="classic-section-tool"
        onClick={() => navigate({ kind: 'page', page: 'profiles', query: { create: '1' } })}
        type="button"
      >
        <Codicon name="add" />
      </button>
      <button
        aria-label={t.t('profiles.importProfile')}
        className="classic-section-tool"
        onClick={() => run('profile.import')}
        type="button"
      >
        <Codicon name="cloud-download" />
      </button>
      <button
        aria-label={t.t('profiles.manageProfiles')}
        className="classic-section-tool"
        onClick={() => navigate({ kind: 'page', page: 'profiles', query: {} })}
        type="button"
      >
        <Codicon name="ellipsis" />
      </button>
      <button
        aria-label={t.t('profiles.connectGateway')}
        className="classic-section-tool"
        onClick={() => navigate({ kind: 'page', page: 'settings', query: { tab: 'gateway' } })}
        type="button"
      >
        <Codicon name="plug" />
      </button>
    </div>
  )
}

export const ClassicSidebar = () => {
  const services = useServices()
  const { newChat } = useCommands()
  const { t, clock } = services
  const [query, setQuery] = useState('')
  const chat = useStore(services.chat)
  const draft = useStore(services.workspace.draftProfile)
  const selected = chat.kind === 'session' ? (chat.owner?.profile ?? null) : draft
  const bots = useStore(services.workspace.layout.bots)
  const setBots = services.workspace.layout.bots.set
  const rail = useProfileRail()
  const simple = useStore(services.look, value => value.simple)
  const showInbox = useHasInbox()
  const known = useStore(services.profiles.state, state => state.value?.profiles)
  const filter = useStore(services.sessionView, view => view.profiles)
  const all = known?.length ? known.map(p => p.name) : [services.backends.home()]
  const scope = profileScope(all, selected, filter)
  return (
    <div className="classic-sidebar">
      <div className="classic-sidebar-tabs">
        <div role="tablist">
          <button
            aria-selected={!bots}
            className="classic-sidebar-tab"
            onClick={() => setBots(false)}
            role="tab"
            type="button"
          >
            {t.t('sidebar.sessions')}
          </button>
          <button
            aria-selected={bots}
            className="classic-sidebar-tab"
            onClick={() => setBots(true)}
            role="tab"
            type="button"
          >
            {t.t('common.bots')}
          </button>
        </div>
        <button
          aria-label={t.t('zones.minimize')}
          className="classic-minimize"
          onClick={() => services.chatsOpen.set(false)}
          type="button"
        />
      </div>
      {bots ? (
        <BotRoster />
      ) : (
        <>
          <ul className="classic-nav">
            <li>
              <button className="classic-nav-row" onClick={() => newChat()} type="button">
                <Codicon name="robot" />
                <span className="classic-nav-label">{t.t('sidebar.nav.new-session')}</span>
                <kbd>Ctrl</kbd>
                <kbd>N</kbd>
              </button>
            </li>
            {NAV.filter(
              item =>
                (item.id !== 'inbox' || showInbox) &&
                (!simple || (item.id !== 'artifacts' && item.id !== 'cron')),
            ).map(item => (
              <li key={item.id}>
                <button
                  className="classic-nav-row"
                  onClick={() => services.navigate({ kind: 'page', page: item.id, query: {} })}
                  type="button"
                >
                  <Codicon name={item.icon} />
                  <span className="classic-nav-label">{t.t(item.key)}</span>
                  {item.id === 'inbox' && <InboxBadge />}
                </button>
              </li>
            ))}
          </ul>
          <label className="classic-search">
            <IconSearch size={14} />
            <input
              aria-label={t.t('sidebar.searchAria')}
              onChange={event => setQuery(event.currentTarget.value)}
              onKeyDown={event => {
                if (event.key === 'Escape' && query !== '') {
                  event.preventDefault()
                  setQuery('')
                }
              }}
              placeholder={t.t('sidebar.searchPlaceholder')}
              type="text"
              value={query}
            />
            {query !== '' && (
              <button
                aria-label={t.t('sidebar.clearSearch')}
                className="classic-search-clear"
                onClick={() => setQuery('')}
                type="button"
              >
                <Codicon name="close" />
              </button>
            )}
          </label>
          {query.trim() === '' ? (
            <Sessions now={clock()} profiles={scope} scoped={selected !== null} />
          ) : (
            <div className="classic-sessions">
              {scope.map(profile => (
                <Results
                  key={profile}
                  now={clock()}
                  profile={profile}
                  multi={scope.length > 1}
                  query={query}
                />
              ))}
            </div>
          )}
          {rail && <ProfileRail onSelect={newChat} selected={selected} />}
        </>
      )}
    </div>
  )
}
