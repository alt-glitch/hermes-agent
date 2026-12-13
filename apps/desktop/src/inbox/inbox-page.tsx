import { useEffect, useState } from 'react'

import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useRefreshShortcut } from '../overlay/refresh'
import { ResolveProfile } from '../profiles/resolve'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { cn } from '../ui/cn'
import { EmptyState } from '../ui/empty-state'
import { TitlebarIcon } from '../ui/icon'
import { PageHeader } from '../ui/page/page-header'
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
    <Button
      aria-keyshortcuts="R"
      aria-label={refresh}
      className="text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground"
      disabled={busy}
      onClick={() => void inbox.refresh()}
      size="icon-titlebar"
      title={refresh}
      variant="ghost"
    >
      <TitlebarIcon name={busy ? 'loading' : 'refresh'} />
    </Button>
  )
  const owner =
    inbox.profile === backends.home() ? null : { connection: backends.connection, profile: inbox.profile }
  const body =
    items === undefined ? (
      state.status === 'failed' ? (
        <div className="grid h-full place-items-center px-6" data-page-surface="" role="alert">
          <EmptyState
            action={
              <Button onClick={() => void inbox.refresh()} size="sm" variant="outline">
                {t.t('common.retry')}
              </Button>
            }
            title={t.t('inbox.loadFailed')}
          />
        </div>
      ) : (
        <div className="grid h-full place-items-center" role="status">
          {t.t('inbox.loading')}
        </div>
      )
    ) : items.length === 0 ? (
      // A page surface, like the sibling pages' empty states: the redesign caps the line width there.
      <div className="grid h-full place-items-center px-6" data-page-surface="">
        <EmptyState
          action={
            <Button
              onClick={() =>
                navigate({
                  kind: 'page',
                  page: 'cron',
                  query: { profile: inbox.profile, connection: backends.connection },
                })
              }
              size="sm"
              variant="outline"
            >
              {t.t('sidebar.nav.cron')}
            </Button>
          }
          description={description}
          title={t.t('inbox.emptyTitle')}
        />
      </div>
    ) : (
      <div className="h-full overflow-y-auto [scrollbar-gutter:stable]">
        {state.status === 'failed' && <p role="alert">{t.t('inbox.loadFailed')}</p>}
        <ul className="mx-auto flex max-w-3xl flex-col gap-2 px-3 pt-1 pb-3">
          {items.map(item => (
            <li key={item.session}>
              <button
                className="flex w-full items-start gap-2.5 rounded-(--portal-radius-settings-card,var(--radius-xl)) bg-(--ui-bg-card) px-4 py-3 text-left hover:bg-[image:linear-gradient(var(--portal-surface-row-hover,var(--chrome-action-hover)),var(--portal-surface-row-hover,var(--chrome-action-hover)))] focus-visible:bg-[image:linear-gradient(var(--portal-surface-row-hover,var(--chrome-action-hover)),var(--portal-surface-row-hover,var(--chrome-action-hover)))] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring/40"
                data-unread={item.unread}
                onClick={() => navigate({ kind: 'session', session: item.session, owner })}
                type="button"
              >
                <span
                  aria-label={item.unread ? t.t('inbox.unread') : undefined}
                  className={cn(
                    'mt-1.5 size-1.5 shrink-0 rounded-full',
                    item.unread ? 'bg-(--ui-success)' : 'bg-transparent',
                  )}
                  role={item.unread ? 'status' : undefined}
                />
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="flex min-w-0 items-center gap-2">
                    <span
                      className={cn(
                        'min-w-0 truncate text-[0.8125rem]',
                        item.unread
                          ? 'font-semibold text-foreground'
                          : 'font-medium text-(--ui-text-secondary)',
                      )}
                    >
                      {item.job_name}
                    </span>
                    {item.running && (
                      <Badge size="xs" variant="warn">
                        {t.t('inbox.running')}
                      </Badge>
                    )}
                    <time
                      className="ml-auto shrink-0 text-[0.6875rem] text-(--ui-text-tertiary) tabular-nums"
                      title={new Date(item.delivered_at * 1000).toLocaleString(t.locale)}
                    >
                      {rowAge(t, now, item.delivered_at * 1000)}
                    </time>
                  </span>
                  <span className="line-clamp-2 text-xs leading-relaxed text-(--ui-text-tertiary)">
                    {item.preview || t.t('inbox.noPreview')}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    )
  // The redesign's routed page: the same H1, description and rows as Library and Routines.
  return (
    <section aria-label={title} className="inbox-page" data-page-surface="">
      <div className="inbox-stage page-stage">
        <PageHeader
          actions={control}
          description={items === undefined || items.length === 0 ? undefined : description}
          title={title}
        />
        <div className="inbox-body">{body}</div>
      </div>
    </section>
  )
}
