/**
 * The classic shell's sidebar: Sessions and Bots tabs, the destination list, session search, the
 * pinned and dated session lists, and the profile rail at the foot.
 */

import type { Session } from '@hermes/wire'
import { IconSearch } from '@tabler/icons-react'
import { useEffect, useReducer, useState } from 'react'

import { useCommands } from '../../commands/commands'
import { useServices } from '../../app/services'
import type { ResourceState } from '../../core/latest'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { useOpenSession, useRowLive } from '../../sessions/open'
import { useListed } from '../../sessions/listed'
import { showsState } from '../../sessions/view'
import { FilterMenu } from '../../menus/filter-menu'
import { useSessionSearch } from '../../sessions/search'
import { sessionTitle } from '../../sessions/title'
import type { Translator } from '../../i18n/load'
import { groupByRecency, weekStart, type Bucket } from '../../sessions/date-groups'
import { SessionMenu } from '../../menus/session-menu'
import { Codicon } from '../../ui/icon'
import { rowAge } from '../../ui/time'
import './sidebar.css'

const rows = (state: ResourceState<{ readonly sessions: readonly Session[] }>): readonly Session[] =>
  state.value?.sessions ?? NONE

const BUCKET_KEYS = {
  today: 'sidebar.dateDivider.today',
  yesterday: 'sidebar.dateDivider.yesterday',
  thisWeek: 'sidebar.dateDivider.thisWeek',
  lastWeek: 'sidebar.dateDivider.lastWeek',
  thisMonth: 'sidebar.dateDivider.thisMonth',
} as const

const bucketLabel = (t: Translator, bucket: Bucket): string => {
  if (bucket.kind === 'month') return new Intl.DateTimeFormat(t.locale, { month: 'long' }).format(bucket.at)
  if (bucket.kind === 'monthYear') {
    return new Intl.DateTimeFormat(t.locale, { month: 'long', year: 'numeric' }).format(bucket.at)
  }
  return t.t(BUCKET_KEYS[bucket.kind])
}

const NAV = [
  { id: 'capabilities', key: 'sidebar.nav.capabilities', icon: 'symbol-misc' },
  { id: 'messaging', key: 'sidebar.nav.messaging', icon: 'comment' },
  { id: 'inbox', key: 'sidebar.nav.inbox', icon: 'inbox' },
  { id: 'artifacts', key: 'sidebar.nav.artifacts', icon: 'files' },
  { id: 'cron', key: 'sidebar.nav.cron', icon: 'watch' },
] as const

const SessionRow = ({
  session,
  now,
  reorder,
}: {
  readonly session: Session
  readonly now: number
  readonly reorder: boolean
}) => {
  const { t, backends, sessionView } = useServices()
  const title = sessionTitle(session)
  const open = useOpenSession(backends.home(), session.id)
  const live = useRowLive(backends.home(), session.id)
  const shown = useStore(sessionView, view => showsState(view, live.state))
  if (!shown) return null
  return (
    <div
      aria-current={open.selected ? 'page' : undefined}
      className="classic-session-row"
      data-selected={open.selected}
    >
      {reorder && (
        <button
          aria-label={`Reorder ${title}`}
          className="classic-session-grip"
          tabIndex={-1}
          type="button"
        />
      )}
      <span aria-hidden className="classic-session-dot" />
      <button className="classic-session-title" onClick={open.go} type="button">
        {title}
      </button>
      <time className="classic-session-age" dateTime={new Date(session.last_active_at * 1000).toISOString()}>
        {rowAge(t, now, session.last_active_at * 1000)}
      </time>
      <SessionMenu
        chat={{ profile: backends.home(), session: session.id }}
        className="classic-session-actions"
        label={t.t('sidebar.row.sessionActions')}
        pinned={session.pinned}
        title={title}
      >
        <Codicon name="ellipsis" />
      </SessionMenu>
    </div>
  )
}

/** Every profile's sessions, re-read when any list changes. */
const useAllSessions = (profiles: readonly string[]): readonly Session[] => {
  const services = useServices()
  const [, changed] = useReducer((n: number) => n + 1, 0)
  const key = profiles.join('\n')
  useEffect(() => {
    const stops = key.split('\n').map(profile => services.sessions(profile).state.subscribe(changed))
    changed()
    return () => stops.forEach(stop => stop())
  }, [key, services])
  return profiles
    .flatMap(profile => rows(services.sessions(profile).state.get()))
    .toSorted((a, b) => b.last_active_at - a.last_active_at)
}

/** A search's rows in one "Results" section, in the order the search gave them. */
const Results = ({ now, query }: { readonly now: number; readonly query: string }) => {
  const services = useServices()
  const { t } = services
  const home = services.backends.home()
  const sessions = useAllSessions([home])
  const loaded = sessions.map(session => ({ profile: home, session }))
  const { rows: found } = useSessionSearch([home], loaded, query)
  return (
    <div className="classic-sessions">
      <div className="classic-section">
        <button aria-expanded className="classic-section-title" type="button">
          <Codicon name="search" />
          {t.t('sidebar.results')}
        </button>
        {found.map(({ session }) => (
          <SessionRow key={session.id} now={now} reorder={false} session={session} />
        ))}
      </div>
    </div>
  )
}

const Sessions = ({ now }: { readonly now: number }) => {
  const services = useServices()
  const { t } = services
  const { newChat } = useCommands()
  const home = services.backends.home()
  const sessions = useListed(home)
  const pinned = sessions.filter(session => session.pinned)
  const rest = sessions.filter(session => !session.pinned)
  const grouped = groupByRecency(rest, session => session.last_active_at * 1000, now, weekStart())
  return (
    <div className="classic-sessions">
      {pinned.length > 0 && (
        <div className="classic-section">
          <button aria-expanded className="classic-section-title" type="button">
            <Codicon name="pinned" />
            {t.t('sidebar.pinned')}
          </button>
          {pinned.map(session => (
            <SessionRow key={session.id} now={now} reorder={false} session={session} />
          ))}
        </div>
      )}
      <div className="classic-section">
        <div className="classic-section-header">
          <button aria-expanded className="classic-section-title" type="button">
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
          <FilterMenu className="classic-section-tool">
            <Codicon name="filter" />
          </FilterMenu>
        </div>
        {grouped.map(row =>
          row.kind === 'row' ? (
            <SessionRow key={row.item.id} now={now} reorder session={row.item} />
          ) : (
            <div className="classic-divider" key={row.bucket.key}>
              <button
                aria-expanded
                aria-label={`Hide ${bucketLabel(t, row.bucket)} sessions`}
                className="classic-divider-label"
                type="button"
              >
                {bucketLabel(t, row.bucket)}
              </button>
              <button
                aria-label={t.t('sidebar.nav.new-session')}
                className="classic-section-tool"
                onClick={() => newChat()}
                type="button"
              >
                <Codicon name="add" />
              </button>
            </div>
          ),
        )}
        <span aria-live="polite" className="sr-only" role="status" />
      </div>
    </div>
  )
}

const ProfileRail = () => {
  const { t, profiles, backends, navigate } = useServices()
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const others = list.filter(profile => profile.name !== backends.home())
  return (
    <div aria-label={t.t('profiles.title')} className="classic-profile-rail" role="group">
      <button
        aria-label={t.t('profiles.showAllProfiles')}
        aria-pressed
        className="classic-profile-chip"
        type="button"
      >
        <Codicon name="home" />
      </button>
      {others.map(profile => (
        <button
          aria-label={profile.name.charAt(0).toUpperCase() + profile.name.slice(1)}
          className="classic-profile-chip"
          key={profile.name}
          type="button"
        >
          {profile.name.charAt(0).toUpperCase()}
        </button>
      ))}
      <span aria-live="polite" className="sr-only" role="status" />
      <span className="classic-profile-spacer" />
      <button aria-label={t.t('profiles.newProfile')} className="classic-section-tool" type="button">
        <Codicon name="add" />
      </button>
      <button aria-label={t.t('profiles.importProfile')} className="classic-section-tool" type="button">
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
      <button aria-label={t.t('profiles.connectGateway')} className="classic-section-tool" type="button">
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
  return (
    <div className="classic-sidebar">
      <div className="classic-sidebar-tabs">
        <div role="tablist">
          <button aria-selected className="classic-sidebar-tab" role="tab" type="button">
            {t.t('sidebar.sessions')}
          </button>
          <button aria-selected={false} className="classic-sidebar-tab" role="tab" type="button">
            {t.t('common.bots')}
          </button>
        </div>
        <button aria-label={t.t('zones.minimize')} className="classic-minimize" type="button" />
      </div>
      <ul className="classic-nav">
        <li>
          <button className="classic-nav-row" onClick={() => newChat()} type="button">
            <Codicon name="robot" />
            <span className="classic-nav-label">{t.t('sidebar.nav.new-session')}</span>
            <kbd>Ctrl</kbd>
            <kbd>N</kbd>
          </button>
        </li>
        {NAV.map(item => (
          <li key={item.id}>
            <button
              className="classic-nav-row"
              onClick={() => services.navigate({ kind: 'page', page: item.id, query: {} })}
              type="button"
            >
              <Codicon name={item.icon} />
              <span className="classic-nav-label">{t.t(item.key)}</span>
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
      {query.trim() === '' ? <Sessions now={clock()} /> : <Results now={clock()} query={query} />}
      <ProfileRail />
    </div>
  )
}
