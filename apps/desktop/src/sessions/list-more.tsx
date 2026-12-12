import { useServices } from '../app/services'
import { useStore } from '../core/react'
import './search-more.css'

/** Advance only the history the person is browsing. */
export const ListMore = ({
  profile,
  archived = false,
  onPage,
}: {
  readonly profile: string
  readonly archived?: boolean
  readonly onPage?: () => void
}) => {
  const { t, sessions, archivedSessions } = useServices()
  const list = archived ? archivedSessions(profile) : sessions(profile)
  const page = useStore(list.state)
  const retry = page.status === 'failed'
  const loading = page.status === 'loading'
  if (!retry && !page.value?.next) return null
  return (
    <button
      type="button"
      className="session-search-more"
      disabled={loading}
      onClick={() => {
        if (retry) void list.retry()
        else {
          onPage?.()
          void list.more()
        }
      }}
    >
      {t.t(loading ? 'sidebar.loading' : retry ? 'common.retry' : 'sidebar.loadMore')}
    </button>
  )
}
