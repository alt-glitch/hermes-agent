/** Collapsed projects need only counts. An expanded project owns its own chat
 * cursor, even when its newest chat is older than the profile's loaded pages. */
import type { Project } from '@hermes/wire'
import { useEffect, useMemo } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useSources } from '../messaging/source-directory'
import { useStore } from '../core/react'
import { sessionPages } from './pages'
import { applyView } from './view'

export const useProjectCounts = (profile: string, projects: readonly Project[], searching: boolean) => {
  const { backends, sessions, archivedSessions, sessionView } = useServices()
  const archived = useStore(sessionView, view => view.archived)
  const live = useStore(sessions(profile).state, page => page.value)
  const archive = useStore(archivedSessions(profile).state, page => (archived ? page.value : null))
  const counts = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client()
        const result = await client.call('projects.counts', { profile, include_archived: archived })
        return new Map(result.counts.map(row => [row.id, row.count]))
      }),
    [backends, profile, archived],
  )
  useEffect(() => {
    if (!searching && projects.length) void counts.load(profile)
  }, [counts, profile, searching, projects, live, archive])
  const totals = useStore(counts.state, state => state.value)
  // The same committed list changes also invalidate any open project's pages.
  const revision = useMemo(() => ({ live, archive, projects }), [live, archive, projects])
  return { totals: searching ? null : totals, revision }
}

export const useProjectPage = (
  profile: string,
  id: string,
  enabled: boolean,
  revision: ReturnType<typeof useProjectCounts>['revision'],
) => {
  const { backends, sessionView } = useServices()
  const view = useStore(sessionView)
  const { labels } = useSources()
  const archived = view.archived
  const pages = useMemo(
    () =>
      sessionPages(profile, async before => {
        const client = await backends.client()
        return client.call('projects.sessions', { profile, id, before, include_archived: archived })
      }),
    [backends, profile, id, archived],
  )
  useEffect(() => {
    if (enabled) void pages.load(profile)
  }, [enabled, pages, profile, revision])
  const page = useStore(pages.state)
  const failed = page.status === 'failed'
  return {
    rows: page.value
      ? applyView(view, page.value.sessions, labels).map(session => ({ session, profile }))
      : null,
    loading: page.status === 'idle' || page.status === 'loading',
    failed,
    more: failed ? pages.retry : page.value?.next ? pages.more : null,
  }
}
