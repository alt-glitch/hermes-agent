import { useEffect, useState } from 'react'

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { EmptyState, PageHeader, PanelPill } from '../overlay/panel'
import { useRefreshShortcut } from '../overlay/refresh'
import { ResolveProfile } from '../profiles/resolve'
import { Codicon } from '../ui/icon'
import { rowAge } from '../ui/time'
import { useInbox } from './context'
import './inbox.css'

export const InboxPage = ({ query }: PageProps) => {
  const inbox = useInbox()
  const owner = query['profile']
  if (owner === undefined && query['connection'] === undefined) return <Results />
  return (
    <ResolveProfile name={owner ?? inbox.profile} connection={query['connection']}>
      {() => <Results />}
    </ResolveProfile>
  )
}

const Results = () => {
  const { t, clock, navigate, backends } = useServices()
  const inbox = useInbox()
  const state = useStore(inbox.state)
  const items = state.value?.items
  const busy = state.status === 'loading'
  const title = t.t('inbox.title')
  const description = t.t('inbox.emptyDesc')
  const refresh = t.t(busy ? 'inbox.refreshing' : 'inbox.refresh')
  const [now, setNow] = useState(clock)
  useEffect(() => {
    void inbox.refresh()
    const timer = setInterval(() => setNow(clock()), 60_000)
    return () => clearInterval(timer)
  }, [inbox, clock])
  useRefreshShortcut(() => void inbox.refresh())

  const control = (
    <button
      aria-label={refresh}
      aria-keyshortcuts="R"
      className="inbox-refresh"
      disabled={busy}
      onClick={() => void inbox.refresh()}
      title={refresh}
      type="button"
    >
      <Codicon name={busy ? 'loading' : 'refresh'} />
    </button>
  )
  const owner =
    inbox.profile === backends.home() ? null : { connection: backends.connection, profile: inbox.profile }
  return (
    <section aria-label={title} className="inbox-page" data-page-surface="">
      {t.shell === 'portal' ? (
        <PageHeader actions={control} description={items?.length ? description : undefined} title={title} />
      ) : (
        <header className="inbox-strip">
          <h2>
            {title} {items && <span>{items.length}</span>}
          </h2>
          {control}
        </header>
      )}
      {items !== undefined && state.status === 'failed' && <p role="alert">{t.t('inbox.loadFailed')}</p>}
      {items === undefined ? (
        state.status === 'failed' ? (
          <div className="inbox-empty" role="alert">
            <EmptyState
              title={t.t('inbox.loadFailed')}
              action={
                <button className="panel-action" onClick={() => void inbox.refresh()} type="button">
                  {t.t('common.retry')}
                </button>
              }
            />
          </div>
        ) : (
          <div className="inbox-empty" role="status">
            {t.t('inbox.loading')}
          </div>
        )
      ) : items.length === 0 ? (
        <div className="inbox-empty">
          <EmptyState
            title={t.t('inbox.emptyTitle')}
            description={description}
            action={
              <button
                className="panel-action"
                onClick={() =>
                  navigate({
                    kind: 'page',
                    page: 'cron',
                    query: { profile: inbox.profile, connection: backends.connection },
                  })
                }
                type="button"
              >
                {t.t('sidebar.nav.cron')}
              </button>
            }
          />
        </div>
      ) : (
        <div className="inbox-body">
          <ul>
            {items.map(item => (
              <li key={item.session}>
                <button
                  className="inbox-item"
                  data-unread={item.unread}
                  onClick={() => navigate({ kind: 'session', session: item.session, owner })}
                  type="button"
                >
                  <span
                    aria-label={item.unread ? t.t('inbox.unread') : undefined}
                    className="inbox-dot"
                    role={item.unread ? 'status' : undefined}
                  />
                  <span className="inbox-name">{item.job_name}</span>
                  {item.running && <PanelPill tone="warn">{t.t('inbox.running')}</PanelPill>}
                  <time title={new Date(item.delivered_at * 1000).toLocaleString(t.locale)}>
                    {rowAge(t, now, item.delivered_at * 1000)}
                  </time>
                  <span className="inbox-preview">{item.preview || t.t('inbox.noPreview')}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
