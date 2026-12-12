import { useServices } from '../app/services'
import type { useSessionSearch } from './search'
import './search-more.css'

export const SearchMore = ({
  search,
}: {
  readonly search: Pick<ReturnType<typeof useSessionSearch>, 'loading' | 'failed' | 'more'>
}) => {
  const { t } = useServices()
  const { more, failed, loading } = search
  if (!more) return null
  const label = failed ? 'common.retry' : loading ? 'sidebar.loading' : 'sidebar.loadMore'
  return (
    <button className="session-search-more" disabled={loading} onClick={() => void more()} type="button">
      {t.t(label)}
    </button>
  )
}
