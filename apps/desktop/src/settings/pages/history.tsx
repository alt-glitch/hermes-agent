/** Chat management is available from Chats & History and existing Command Center links. */
import type { Session } from '@hermes/wire'
import { IconBookmark, IconBookmarkFilled, IconDownload, IconTrash } from '@tabler/icons-react'
import { useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import { ConfirmDialog } from '../../menus/dialogs'
import { deleteChat, exportChat, openChat, pinChat } from '../../menus/session-actions'
import { ListMore } from '../../sessions/list-more'
import { useSessionSearch } from '../../sessions/search'
import { SearchMore } from '../../sessions/search-more'
import './history.css'

const when = (session: Session): string =>
  new Date((session.last_active_at || session.started_at) * 1000).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })

const title = (session: Session): string => session.title ?? session.preview

export const History = () => {
  const [query, setQuery] = useState('')
  const services = useServices()
  const { t, backends } = services
  const profile = backends.home()
  const sessions = useStore(services.sessions(profile).state, state => state.value?.sessions ?? NONE)
  const [doomed, setDoomed] = useState<Session | null>(null)
  const search = useSessionSearch(profile, sessions, query)
  const searching = query.trim() !== ''
  const shown = searching ? search.rows : sessions
  const ref = (session: Session) => ({ profile, session: session.id })
  return (
    <div className="s-history">
      <input
        className="s-input"
        type="search"
        aria-label={t.t('sidebar.searchPlaceholder')}
        placeholder={t.t('sidebar.searchPlaceholder')}
        value={query}
        onChange={event => setQuery(event.target.value)}
      />
      {!shown.length && !search.loading && (
        <p className="s-note">{t.t(searching ? 'commandCenter.noResults' : 'commandCenter.noSessions')}</p>
      )}
      <ul className="s-history-sessions">
        {shown.map(session => (
          <li className="s-history-session" key={session.id}>
            <button
              className="s-history-session-open"
              onClick={() => openChat(services, ref(session))}
              type="button"
            >
              <span className="s-history-session-title">{title(session)}</span>
              <span className="s-note">{when(session)}</span>
            </button>
            <span className="s-history-session-tools">
              <button
                aria-label={t.t(session.pinned ? 'commandCenter.unpinSession' : 'commandCenter.pinSession')}
                className="s-icon"
                onClick={() => void pinChat(services, ref(session), !session.pinned)}
                type="button"
              >
                {session.pinned ? <IconBookmarkFilled size={14} /> : <IconBookmark size={14} />}
              </button>
              <button
                aria-label={t.t('commandCenter.exportSession')}
                className="s-icon"
                onClick={() => void exportChat(services, ref(session))}
                type="button"
              >
                <IconDownload size={14} />
              </button>
              <button
                aria-label={t.t('commandCenter.deleteSession')}
                className="s-icon"
                onClick={() => setDoomed(session)}
                type="button"
              >
                <IconTrash size={14} />
              </button>
            </span>
          </li>
        ))}
      </ul>
      {searching ? <SearchMore search={search} /> : <ListMore profile={profile} />}
      <ConfirmDialog
        busyLabel={t.t('commandCenter.deleteSession')}
        confirmLabel={t.t('common.delete')}
        description={doomed === null ? '' : t.t('settings.sessions.deleteConfirm', { title: title(doomed) })}
        failedLabel={t.t('settings.sessions.deleteFailed')}
        onConfirm={async () => {
          if (doomed !== null) await deleteChat(services, ref(doomed))
        }}
        onOpenChange={open => !open && setDoomed(null)}
        open={doomed !== null}
        title={t.t('commandCenter.deleteSession')}
      />
    </div>
  )
}
