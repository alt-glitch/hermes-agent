/** The execution ledger and its stored conversations, newest first. */
import type { CronAttempt, CronJobId } from '@hermes/wire'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { MessageKey } from '../i18n/types'
import { Codicon } from '../ui/icon'
import { formatRunTime } from './model'
import { createRunHistory, queued, type CronPage } from './store'

const status: Record<CronAttempt['status'], MessageKey> = {
  claimed: 'cron.queuedRun',
  running: 'features.routines.runChips.running',
  completed: 'features.routines.runChips.succeeded',
  failed: 'features.routines.runChips.failed',
  cancelled: 'features.routines.runChips.stopped',
  missed: 'features.routines.runChips.missed',
  unknown: 'messaging.unknown',
}

export const History = ({
  page,
  id,
  expanded,
}: {
  readonly page: CronPage
  readonly id: CronJobId
  readonly expanded: boolean
}) => {
  const { t, navigate, backends } = useServices()
  const [open, setOpen] = useState(expanded)
  const end = useRef<HTMLButtonElement>(null)
  const snapshot = useStore(page.jobs.state, state => state.value)
  const sending = useStore(page.triggering, ids => ids.has(id))
  const requested = snapshot?.options?.find(row => row.id === id)?.queued_at
  const waiting = !snapshot?.live?.some(run => run.id === id) && (sending || queued(requested))
  const history = useMemo(
    () => createRunHistory(async limit => (await page.client()).call('cron.history', { id, limit })),
    [id, page],
  )
  const state = useStore(history.state)
  const runs = state.value?.runs
  const owner =
    page.profile === backends.home() ? null : { connection: backends.connection, profile: page.profile }
  useEffect(() => {
    if (open) void history.load()
  }, [history, open, snapshot])
  useEffect(() => {
    if (!end.current) return
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) void history.more()
    })
    observer.observe(end.current)
    return () => observer.disconnect()
  }, [history, open, state])
  return (
    <section className="cron-history">
      <button
        type="button"
        className="cron-history-toggle"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
        {t.t('cron.runHistory')}
      </button>
      {open && (
        <div>
          {!runs && state.status === 'loading' && <span role="status">{t.t('cron.loading')}</span>}
          {waiting && (
            <div className="cron-attempt" role="status">
              <span>{requested ? formatRunTime(requested) : '—'}</span>
              <span>—</span>
              <span>{t.t('cron.queuedRun')}</span>
            </div>
          )}
          {!waiting && runs?.length === 0 && <p>{t.t('cron.noRuns')}</p>}
          {!!runs?.length && (
            <>
              <div className="cron-attempt cron-attempt-columns">
                <span>{t.t('features.routines.runColumns.when')}</span>
                <span>{t.t('features.routines.runColumns.duration')}</span>
                <span>{t.t('features.routines.runColumns.outcome')}</span>
              </div>
              {runs.map(run => {
                const { session } = run
                const seconds =
                  run.finished_at === null ? null : Math.max(0, Math.round(run.finished_at - run.started_at))
                const label = run.stopping
                  ? 'cron.control.stopping'
                  : run.delivery === 'failed'
                    ? 'features.routines.runChips.delivery'
                    : status[run.status]
                const detail = (
                  <>
                    <span>{formatRunTime(run.started_at)}</span>
                    <span>
                      {seconds === null
                        ? '—'
                        : new Intl.NumberFormat(t.locale, { style: 'unit', unit: 'second' }).format(seconds)}
                    </span>
                    <span>{t.t(label)}</span>
                    {run.preview && <span className="cron-attempt-error">{run.preview}</span>}
                    {run.error && <span className="cron-attempt-error">{run.error}</span>}
                  </>
                )
                const key = run.execution ?? session ?? run.started_at
                return session === null ? (
                  <div key={key} className="cron-attempt">
                    {detail}
                  </div>
                ) : (
                  <button
                    key={key}
                    className="cron-attempt"
                    type="button"
                    onClick={() => navigate({ kind: 'session', session, owner })}
                  >
                    {detail}
                    <span className="cron-attempt-open">
                      {t.t(
                        run.status === 'failed'
                          ? 'features.routines.actions.viewError'
                          : 'features.routines.actions.view',
                      )}
                    </span>
                  </button>
                )
              })}
              {history.canGrow() && (
                <button ref={end} className="panel-action" type="button" onClick={() => void history.more()}>
                  {t.t('sidebar.loadMore')}
                </button>
              )}
              {runs.length === 100 && <p>{t.t('features.routines.newestRuns', { count: runs.length })}</p>}
            </>
          )}
          {state.status === 'failed' && (
            <button className="panel-action" type="button" onClick={() => void history.load()}>
              {t.t('common.retry')}
            </button>
          )}
        </div>
      )}
    </section>
  )
}
