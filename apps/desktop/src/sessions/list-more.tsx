import { useServices } from '../app/services'
import { useStore } from '../core/react'
import './search-more.css'

/** Active and archived lists each have their own cursor. */
export const ListMore = ({
  profile,
  multi = false,
}: {
  readonly profile: string
  readonly multi?: boolean
}) => {
  const { t, sessions, archivedSessions, sessionView } = useServices()
  const list = sessions(profile)
  const archive = archivedSessions(profile)
  const live = useStore(list.state)
  const old = useStore(archive.state)
  const archived = useStore(sessionView, view => view.archived)
  const current = archived
    ? ([
        [list, live],
        [archive, old],
      ] as const)
    : ([[list, live]] as const)
  const retry = current.filter(([, page]) => page.status === 'failed')
  const more = current.filter(([, page]) => page.value?.next)
  const loading = current.some(([, page]) => page.status === 'loading')
  if (!retry.length && !more.length) return null
  const load = () => {
    for (const [resource, page] of retry.length ? retry : more) {
      if (page.status === 'failed') void resource.retry()
      else void resource.more()
    }
  }
  return (
    <button type="button" className="session-search-more" disabled={loading} onClick={load}>
      {multi ? profile + ' · ' : ''}
      {t.t(loading ? 'sidebar.loading' : retry.length ? 'common.retry' : 'sidebar.loadMore')}
    </button>
  )
}
