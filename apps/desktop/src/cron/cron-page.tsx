/**
 * `#/cron`: scheduled jobs. Classic: Scheduled jobs (the job list with blueprints under it beside
 * the selected job: schedule, last and next run, delivery, prompt; Pause or Resume, Trigger now,
 * Edit, Delete). Portal: Routines (one card per job with the same actions). Both read `cron.list`
 * and write with `cron.save`, `cron.delete` and `cron.run`; what each write came to is shown in
 * main's words.
 *
 * The execution ledger supplies run history and the identity Stop targets.
 */

import { parseId, type CronJob, type CronJobId } from '@hermes/wire'
import { useEffect, useMemo, useRef, useState } from 'react'

import type { PageProps } from '../app/pages'
import { ResolveProfile } from '../profiles/resolve'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import type { MenuEntry } from '../menus/menu'
import { useRefreshShortcut } from '../overlay/refresh'
import { OverlayFrame } from '../overlay/frame'
import {
  EmptyState,
  Outcome,
  PageHeader,
  PanelAction,
  PanelAddButton,
  PanelBody,
  PanelDetail,
  PanelEmpty,
  PanelHeader,
  PanelList,
  PanelListRow,
  PanelMeta,
  PanelPill,
  PanelSectionLabel,
} from '../overlay/panel'
import { Codicon } from '../ui/icon'
import { CronEditor, type EditorTarget, type RoutineOwner } from './editor'
import { History } from './history'
import {
  ROUTINE_GROUPS,
  STATE_LABEL,
  STATE_TONE,
  formatRunTime,
  jobState,
  jobTitle,
  routineGroups,
  routineSchedule,
} from './model'
import { createCronPage, queued, type CronPage as CronPageState } from './store'
import { useRemoval } from './removal'
import { useRoutineSources } from './sources'
import './cron.css'

export const CronPage = ({ query }: PageProps) => {
  const { backends } = useServices()
  const active = useChatProfile()
  const profile = query['profile'] ?? active
  const target = parseId('CronJobId', query['job'] ?? '')
  const creating = !target && query['action'] === 'create'
  const key = JSON.stringify([backends.connection, profile, target, creating])
  const view = <OwnedCronPage key={key} profile={profile} target={target} creating={creating} />
  if (query['profile'] === undefined && query['connection'] === undefined) return view
  return (
    <ResolveProfile name={profile} connection={query['connection']}>
      {() => view}
    </ResolveProfile>
  )
}

const OwnedCronPage = ({
  profile,
  target,
  creating,
}: Omit<JobsProps, 'page'> & { readonly profile: string }) => {
  const { look, backends, t } = useServices()
  const page = useMemo(
    () => createCronPage({ client: () => backends.client(profile), t, profile }),
    [backends, profile, t],
  )
  useEffect(() => page.watch(), [page])
  const shell = useStore(look, value => value.shell)
  return shell === 'portal' ? (
    <Routines page={page} target={target} creating={creating} />
  ) : (
    <ScheduledJobs page={page} target={target} creating={creating} />
  )
}

/** The dialogs both shells share: the editor and the delete question. */
const useJobDialogs = (
  page: CronPageState,
  creating: boolean,
  remove?: (owner: CronPageState, job: CronJob, revision: string) => Promise<void>,
  owners: readonly RoutineOwner[] = NONE,
) => {
  const { t } = useServices()
  const [editor, edit] = useState<{ target: EditorTarget; owner: CronPageState }>({
    target: creating ? { mode: 'create', blueprint: null } : { mode: 'closed' },
    owner: page,
  })
  const [deleting, setDeleting] = useState<{
    owner: CronPageState
    job: CronJob
    revision: string
  } | null>(null)
  const setEditor = (target: EditorTarget, owner = page) => edit({ target, owner })
  const confirm = (job: CronJob, owner = page) => {
    const revision = owner.reference(job).revision ?? ''
    setDeleting({ owner, job, revision })
  }
  const dialogs = (
    <>
      <CronEditor
        page={editor.owner}
        owners={owners}
        onClose={() => setEditor({ mode: 'closed' })}
        target={editor.target}
      />
      <ConfirmDialog
        busyLabel={t.t('cron.deleting')}
        confirmLabel={t.t('common.delete')}
        description={
          deleting === null
            ? ''
            : `${t.t('cron.deleteDescPrefix')}${jobTitle(deleting.job)}${t.t('cron.deleteDescSuffix')}`
        }
        failedLabel={t.t('cron.failedDelete')}
        onConfirm={async () => {
          if (!deleting) return
          const { owner, job, revision } = deleting
          await (remove ? remove(owner, job, revision) : owner.remove(job))
        }}
        onOpenChange={open => !open && setDeleting(null)}
        open={deleting !== null}
        title={t.t('cron.deleteTitle')}
      />
    </>
  )
  return { dialogs, setEditor, setDeleting: confirm }
}

const JobActions = ({ page, job }: { readonly page: CronPageState; readonly job: CronJob }) => {
  const { t } = useServices()
  const busy = useStore(page.busy, ids => ids.has(job.id))
  const current = useStore(page.jobs.state, state => state.value?.live?.find(run => run.id === job.id))
  const saved = useStore(page.jobs.state, state => state.value?.options?.find(item => item.id === job.id))
  const sending = useStore(page.triggering, ids => ids.has(job.id))
  const waiting = !current && (sending || queued(saved?.queued_at))
  const paused = !job.enabled
  return (
    <div className="cron-actions">
      {current?.execution && (
        <PanelAction
          disabled={busy || current.stopping}
          icon="debug-stop"
          onClick={() => current.execution && void page.stop(job, current.execution)}
        >
          {t.t(current.stopping ? 'cron.control.stopping' : 'cron.control.stop')}
        </PanelAction>
      )}
      {!saved?.spent && (
        <PanelAction
          disabled={busy}
          icon={paused ? 'play' : 'debug-pause'}
          onClick={() => void page.setEnabled(job, paused)}
        >
          {paused ? t.t('cron.resumeTitle') : t.t('cron.pauseTitle')}
        </PanelAction>
      )}
      <PanelAction
        disabled={busy || !!current || waiting}
        icon="zap"
        onClick={() => void page.run(job)}
        primary
      >
        {t.t(waiting ? 'cron.queuedRun' : 'cron.triggerNow')}
      </PanelAction>
    </div>
  )
}

const JobFacts = ({ job, page }: { readonly job: CronJob; readonly page: CronPageState }) => {
  const { t } = useServices()
  const saved = useStore(page.jobs.state, state => state.value?.options?.find(row => row.id === job.id))
  const overdue = job.next_run_at !== null && job.enabled && job.next_run_at * 1000 + 15 * 60_000 < Date.now()
  const destinations = job.deliver.split(',').map(token => {
    const id = token.trim()
    return id === 'local' ? t.t('cron.deliveryLabels.local') : id === 'inbox' ? t.t('inbox.title') : id
  })
  const rows = [
    { label: t.t('cron.frequencyLabel'), value: job.schedule || '—' },
    { label: t.t('cron.last').replace(/:$/, ''), value: formatRunTime(job.last_run_at) },
    {
      label: (overdue ? t.t('cron.overdueSince') : t.t('cron.next')).replace(/:$/, ''),
      value: saved?.completed ? t.t('cron.states.completed') : formatRunTime(job.next_run_at),
    },
    { label: t.t('cron.deliverLabel'), value: destinations.join(', ') },
  ]
  if (saved?.script) rows.push({ label: t.t('cron.scriptLabel'), value: saved.script })
  if (saved?.model && !saved.script_only)
    rows.push({ label: t.t('cron.modelLabel'), value: saved.model.model })
  if (typeof saved?.catch_up === 'boolean')
    rows.push({
      label: t.t('cron.control.catchUpLabel'),
      value: t.t(saved.catch_up ? 'cron.control.catchUpChoices.run' : 'cron.control.catchUpChoices.skip'),
    })
  return (
    <>
      <PanelMeta rows={rows} />
      {saved?.cancelled ? (
        <p className="cron-field-hint">
          {t.t('cron.control.lastCancelled', {
            reason: saved.last_error?.replace(/^Cancelled: /, '') || 'empty',
          })}
        </p>
      ) : (
        saved?.last_error && (
          <p className="cron-last-error" title={saved.last_error}>
            {t.t('cron.lastRunFailed')} {saved.last_error.slice(0, 200)}
          </p>
        )
      )}
    </>
  )
}

interface JobsProps {
  readonly page: CronPageState
  readonly target: CronJobId | null
  readonly creating: boolean
}

const ScheduledJobs = ({ page, target, creating }: JobsProps) => {
  const { t } = useServices()
  const state = useStore(page.jobs.state)
  const outcome = useStore(page.outcome)
  const jobs = state.value?.jobs ?? NONE
  useRefreshShortcut(() => void page.reload())
  const { dialogs, setEditor, setDeleting } = useJobDialogs(page, creating)
  const [selected, setSelected] = useState<CronJobId | null>(target)
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const matches = (text: string): boolean => text.toLowerCase().includes(needle)
  const visible = jobs.filter(
    job => needle === '' || matches(job.name) || matches(job.prompt) || matches(job.schedule),
  )
  const catalog = useStore(page.templates.state)
  const blueprints = (catalog.value?.blueprints ?? NONE).filter(
    item => needle === '' || matches(item.title) || matches(item.description),
  )
  const current = visible.find(job => job.id === selected) ?? visible[0] ?? null
  const create = () => setEditor({ mode: 'create', blueprint: null })

  const menu = (job: CronJob): MenuEntry[] => [
    {
      kind: 'item',
      key: 'edit',
      label: t.t('cron.edit'),
      icon: 'edit',
      onSelect: () => setEditor({ mode: 'edit', job }),
    },
    {
      kind: 'item',
      key: 'delete',
      label: t.t('common.delete'),
      icon: 'trash',
      tone: 'danger',
      onSelect: () => setDeleting(job),
    },
  ]

  const body =
    state.value === null && state.status !== 'failed' ? (
      <PanelEmpty icon="loading" title={t.t('cron.loading')} />
    ) : state.value === null ? (
      <PanelEmpty
        action={
          <button className="panel-action" data-primary onClick={() => void page.reload()} type="button">
            {t.t('common.retry')}
          </button>
        }
        icon="error"
        title={t.t('cron.failedLoad')}
      />
    ) : (
      <PanelBody>
        <PanelList search={{ label: t.t('cron.search'), value: query, onChange: setQuery }}>
          {visible.map(job => (
            <PanelListRow
              active={current?.id === job.id}
              key={job.id}
              lead={<span aria-hidden className="cron-dot" data-state={jobState(job)} />}
              menu={menu(job)}
              menuLabel={t.t('cron.manage')}
              onSelect={() => setSelected(job.id)}
              title={jobTitle(job)}
            />
          ))}
          {visible.length === 0 && (
            <p className="cron-list-empty">
              {needle === '' ? t.t('cron.emptyTitleNew') : t.t('cron.emptyTitleSearch')}
            </p>
          )}
          <PanelAddButton label={t.t('cron.newCron')} onClick={create} />
          {catalog.status === 'failed' && (
            <button className="panel-action" type="button" onClick={() => void page.loadTemplates()}>
              {t.t('features.routines.templatesFailed')} {t.t('common.retry')}
            </button>
          )}
          {blueprints.length > 0 && (
            <>
              <div className="cron-blueprints-label">
                <PanelSectionLabel>{t.t('cron.blueprints.tab')}</PanelSectionLabel>
              </div>
              {blueprints.map(item => (
                <PanelListRow
                  active={false}
                  key={item.key}
                  lead={<Codicon className="cron-blueprint-icon" name="rocket" />}
                  onSelect={() => setEditor({ mode: 'create', blueprint: item.key })}
                  title={item.plugin ? `${item.title} · ${item.plugin}` : item.title}
                />
              ))}
            </>
          )}
        </PanelList>
        {current === null ? (
          needle !== '' ? (
            <PanelEmpty description={t.t('cron.emptyDescSearch')} icon="search" />
          ) : (
            <PanelEmpty
              action={
                jobs.length === 0 ? (
                  <button className="panel-action" data-primary onClick={create} type="button">
                    {t.t('cron.newCron')}
                  </button>
                ) : undefined
              }
              description={t.t('cron.emptyDescNew')}
              icon="watch"
              title={jobs.length === 0 ? t.t('cron.emptyTitleNew') : undefined}
            />
          )
        ) : (
          <PanelDetail>
            <Outcome outcome={outcome} />
            <header className="cron-detail-header">
              <div className="cron-detail-title">
                <div className="cron-detail-name">
                  <h3>{jobTitle(current)}</h3>
                  <PanelPill tone={STATE_TONE[jobState(current)]}>
                    {t.t(STATE_LABEL[jobState(current)])}
                  </PanelPill>
                </div>
                <JobActions job={current} page={page} />
              </div>
              <JobFacts page={page} job={current} />
            </header>
            {current.prompt !== '' && (
              <section className="cron-prompt-section">
                <PanelSectionLabel>{t.t('cron.promptLabel')}</PanelSectionLabel>
                <pre className="cron-prompt-block">{current.prompt}</pre>
              </section>
            )}
            <History page={page} id={current.id} key={current.id} expanded />
          </PanelDetail>
        )}
      </PanelBody>
    )

  return (
    <OverlayFrame closeLabel={t.t('cron.close')}>
      <div className="panel">
        <PanelHeader subtitle={t.t('cron.count', { count: jobs.length })} title={t.t('cron.title')} />
        {state.status === 'failed' && state.value && (
          <div className="routines-deleted" role="alert">
            <span>{t.t('cron.failedLoad')}</span>
            <button type="button" onClick={() => void page.reload()}>
              {t.t('common.retry')}
            </button>
          </div>
        )}
        {current === null && <Outcome outcome={outcome} />}
        {body}
      </div>
      {dialogs}
    </OverlayFrame>
  )
}

/** Portal combines the machine's agents by state. Job IDs are local to one
 * owner, including while a neighbouring card is active during Undo. */
const routineKey = (page: CronPageState, id: CronJobId) => page.profile + '\0' + id

const Routines = ({ page, target, creating }: JobsProps) => {
  const { t } = useServices()
  const { owners, snapshots, outcome, retry, failed, failureLabels, loading } = useRoutineSources(page)
  useRefreshShortcut(() => {
    for (const owner of owners) void owner.page.reload()
  })
  const [selected, select] = useState<string | null>(target ? routineKey(page, target) : null)
  const [query, setQuery] = useState('')
  const { banner, hold } = useRemoval()
  const count = snapshots.reduce((sum, item) => sum + (item.state.value?.jobs.length ?? 0), 0)
  const searching = count >= 9 || owners.length > 1
  const when = (job: CronJob) => routineSchedule(job, t)
  const now = Date.now()
  const all = snapshots.map(({ page: owner, state, label }) => ({
    owner,
    label,
    buckets: routineGroups(
      state.value?.jobs ?? NONE,
      state.value?.options ?? NONE,
      searching && !selected ? query : '',
      now,
      label + ' ' + owner.profile,
      when,
    ),
  }))
  const groups = ROUTINE_GROUPS.map(group => ({
    group,
    rows: all
      .flatMap(({ owner, label, buckets }) =>
        buckets[group].map(item => ({ ...item, owner, label, key: routineKey(owner, item.job.id) })),
      )
      .toSorted((a, b) => jobTitle(a.job).localeCompare(jobTitle(b.job)) || a.label.localeCompare(b.label)),
  }))
  const ordered = groups.flatMap(group => group.rows)
  const current = ordered.find(row => row.key === selected)
  const destination = useRef<HTMLElement>(null)
  const id = current?.key
  useEffect(() => {
    if (id) destination.current?.focus()
    else if (!loading && selected) select(null)
  }, [id, loading, selected])

  const { dialogs, setEditor, setDeleting } = useJobDialogs(
    page,
    creating,
    async (owner, job, revision) => {
      const key = routineKey(owner, job.id)
      const index = ordered.findIndex(row => row.key === key)
      await hold(owner, job, revision)
      if (selected === key) select((ordered[index + 1] ?? ordered[index - 1])?.key ?? null)
    },
    owners,
  )
  const create = (
    <button
      className="routines-new"
      onClick={() => setEditor({ mode: 'create', blueprint: null })}
      type="button"
    >
      <Codicon name="add" />
      {t.t('cron.newCron')}
    </button>
  )
  const card = ({ job, status, owner, key, label: agent }: (typeof ordered)[number], detail: boolean) => {
    const problem = status === 'overdue' || status === 'delivery'
    const label = problem
      ? t.t(`features.routines.status.${status}`)
      : status === 'finished'
        ? t.t('features.routines.status.finished')
        : t.t(STATE_LABEL[status])
    const tone = problem ? 'bad' : status === 'finished' ? 'good' : STATE_TONE[status]
    const title = jobTitle(job)
    return (
      <article
        key={key}
        aria-label={title}
        className="routines-card"
        data-detail={detail}
        ref={detail ? destination : null}
        tabIndex={detail ? -1 : undefined}
      >
        <div className="routines-card-head">
          <div className="routines-copy">
            <h2>
              {detail ? (
                title
              ) : (
                <button type="button" onClick={() => select(key)}>
                  {title}
                </button>
              )}
            </h2>
            {owners.length > 1 && <span className="routines-owner">{agent}</span>}
            {!detail && <span>{when(job)}</span>}
          </div>
          <PanelPill tone={tone}>{label}</PanelPill>
          <JobActions job={job} page={owner} />
          <button
            aria-label={t.t('cron.edit')}
            title={t.t('cron.edit')}
            className="routines-icon"
            onClick={() => setEditor({ mode: 'edit', job }, owner)}
            type="button"
          >
            <Codicon name="edit" />
          </button>
          <button
            aria-label={t.t('common.delete')}
            title={t.t('common.delete')}
            className="routines-icon"
            onClick={() => setDeleting(job, owner)}
            type="button"
          >
            <Codicon name="trash" />
          </button>
          {!detail && (
            <button
              className="routines-icon"
              type="button"
              onClick={() => select(key)}
              aria-label={t.t('features.routines.actions.view')}
            >
              <Codicon name="chevron-right" />
            </button>
          )}
        </div>
        {detail && (
          <>
            <JobFacts page={owner} job={job} />
            {job.prompt !== '' && <p className="routines-prompt">{job.prompt}</p>}
            {status === 'overdue' && (
              <p className="cron-last-error">{t.t('features.routines.banner.overdueHint')}</p>
            )}
          </>
        )}
        <History page={owner} id={job.id} expanded={detail} />
      </article>
    )
  }

  return (
    <OverlayFrame closeLabel={t.t('cron.close')} hideClose>
      <div className="panel">
        {current ? (
          <nav className="routines-path">
            <button type="button" onClick={() => select(null)}>
              {t.t('cron.title')}
            </button>
            <span aria-hidden>/</span>
            <span>{jobTitle(current.job)}</span>
          </nav>
        ) : (
          <PageHeader title={t.t('cron.title')} actions={count > 0 && create} />
        )}
        {banner}
        <Outcome outcome={outcome} />
        {failed && (
          <div className="routines-deleted" role="alert">
            <span>{[t.t('cron.failedLoad'), failureLabels].filter(Boolean).join(' · ')}</span>
            <button type="button" onClick={retry}>
              {t.t('common.retry')}
            </button>
          </div>
        )}
        {loading && <div role="status">{t.t('cron.loading')}</div>}
        {current ? (
          card(current, true)
        ) : count === 0 ? (
          failed || loading ? null : (
            <div className="panel-empty-card">
              <EmptyState
                action={create}
                description={t.t('features.routines.emptyDescription')}
                title={t.t('cron.emptyTitleNew')}
              />
            </div>
          )
        ) : (
          <div className="routines-list">
            {searching && (
              <input
                type="search"
                className="cron-input"
                aria-label={t.t('features.routines.search')}
                placeholder={t.t('features.routines.search')}
                value={query}
                onChange={event => setQuery(event.target.value)}
              />
            )}
            {!ordered.length && <p>{t.t('features.routines.noMatchesDescription')}</p>}
            {groups.map(
              ({ group, rows }) =>
                rows.length > 0 && (
                  <section key={group} className="routines-group">
                    <div className="routines-heading">
                      <span>{t.t(`features.routines.groups.${group}`)}</span>
                      <span>{rows.length}</span>
                    </div>
                    {rows.map(row => card(row, false))}
                  </section>
                ),
            )}
          </div>
        )}
      </div>
      {dialogs}
    </OverlayFrame>
  )
}
