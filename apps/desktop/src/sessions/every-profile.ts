/** The loaded chats of several profiles at once. A page and its archive have separate cursors. */
import type { Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { owner, refKey } from '../core/ids'
import { useStore } from '../core/react'
import { combine, derive, NONE } from '../core/store'
import { useSources } from '../messaging/source-directory'
import type { PlatformLabels } from '../messaging/sources'
import { compareSessions, isMessaging, type SessionView } from './view'

export interface ProfileSession {
  readonly profile: string
  readonly session: Session
}

export const rowKey = (connection: string, { profile, session }: ProfileSession) =>
  refKey({ owner: owner(connection, profile), sessionId: session.id })

export const profileScope = (all: readonly string[], selected: string | null, filter: readonly string[]) => {
  if (selected) return [selected]
  const matching = all.filter(name => filter.includes(name))
  return matching.length ? matching : all
}

export const historyRows = (
  connection: string,
  rows: readonly ProfileSession[],
  view: SessionView,
  labels?: PlatformLabels,
): ProfileSession[] => {
  const byOwner = new Map<string, ProfileSession>()
  for (const row of rows) {
    if ((row.session.archived && !view.archived) || (view.hideMessaging && isMessaging(row.session, labels)))
      continue
    const key = rowKey(connection, row)
    if (!byOwner.has(key) || !row.session.archived) byOwner.set(key, row)
  }
  return [...byOwner.values()].toSorted((a, b) => compareSessions(view, a.session, b.session))
}

export const useEveryProfileSessions = (profiles: readonly string[], includeArchived = true) => {
  const services = useServices()
  const view = useStore(services.sessionView)
  const { labels } = useSources()
  const archived = includeArchived && view.archived
  const key = profiles.join('\n')
  const names = useMemo(() => (key === '' ? NONE : key.split('\n')), [key])
  const every = useMemo(() => {
    const lists = names.flatMap(profile =>
      (archived ? [services.sessions, services.archivedSessions] : [services.sessions]).map(list =>
        derive(list(profile).state, state => ({
          profile,
          pending: state.status === 'idle' || state.status === 'loading',
          incomplete:
            (!archived || list === services.archivedSessions) &&
            (state.status !== 'ready' || !!state.value.next),
          rows: (state.value?.sessions ?? NONE).map(session => ({ profile, session })),
        })),
      ),
    )
    return combine(lists)
  }, [names, services, archived])
  useEffect(() => {
    if (archived) for (const profile of names) void services.archivedSessions(profile).load(profile)
  }, [names, archived, services])
  const pages = useStore(every)
  return useMemo(
    () => ({
      rows: historyRows(
        services.backends.connection,
        pages.flatMap(page => page.rows),
        view,
        labels,
      ),
      pending: pages.some(page => page.pending),
      // Keep an agent's Load older or Retry reachable, even when no loaded row matches.
      incomplete: new Set(pages.filter(page => page.incomplete).map(page => page.profile)),
    }),
    [pages, services, view, labels],
  )
}
