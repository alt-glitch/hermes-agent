/**
 * `#/cron`: scheduled jobs. Classic: Scheduled jobs (the job list with blueprints under it beside
 * the selected job: schedule, last and next run, delivery, prompt; Pause or Resume, Trigger now,
 * Edit, Delete). Portal: Routines (one card per job with the same actions). Both read `cron.list`
 * and write with `cron.save`, `cron.delete` and `cron.run`; what each write came to is shown in
 * main's words.
 *
 * The execution ledger supplies run history and the identity Stop targets.
 */

import { parseProfileId } from '@hermes/desktop-ipc'
import { parseId, type CronJob, type CronJobId } from '@hermes/wire'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import type { MenuEntry } from '../menus/menu'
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
import { CronEditor, type EditorTarget } from './editor'
import { History } from './history'
import { STATE_LABEL, STATE_TONE, formatRunTime, jobState, jobTitle } from './model'
import { createCronPage, type CronPage as CronPageState } from './store'
import './cron.css'

export const CronPage = () => {
  const { look, route, backends, t } = useServices()
  const active = useChatProfile()
  const named = useStore(route, value =>
    value.kind === 'page' && value.page === 'cron' ? parseProfileId(value.query['profile'] ?? '') : null,
  )
  const target = useStore(route, value =>
    value.kind === 'page' && value.page === 'cron' ? parseId('CronJobId', value.query['job'] ?? '') : null,
  )
  const profile = named ?? active
  const key = profile + '\0' + (target ?? '')
  const page = useMemo(
    () => createCronPage({ client: () => backends.client(profile), t, profile }),
    [backends, profile, t],
  )
  useEffect(() => page.watch(), [page])
  const shell = useStore(look, value => value.shell)
  return shell === 'portal' ? (
    <Routines key={key} page={page} target={target} />
  ) : (
    <ScheduledJobs key={key} page={page} target={target} />
  )
}

/** The dialogs both shells share: the editor and the delete question. */
const useJobDialogs = (page: CronPageState) => {
  const { t } = useServices()
  const [editor, setEditor] = useState<EditorTarget>({ mode: 'closed' })
  const [deleting, setDeleting] = useState<CronJob | null>(null)
  const dialogs = (
    <>
      <CronEditor
        page={page}
        onClose={() => setEditor({ mode: 'closed' })}
        onSave={job => page.save(job)}
        target={editor}
      />
      <ConfirmDialog
        busyLabel={t.t('cron.deleting')}
        confirmLabel={t.t('common.delete')}
        description={
          deleting === null
            ? ''
            : `${t.t('cron.deleteDescPrefix')}${jobTitle(deleting)}${t.t('cron.deleteDescSuffix')}`
        }
        failedLabel={t.t('cron.failedDelete')}
        onConfirm={async () => {
          if (deleting !== null) await page.remove(deleting)
        }}
        onOpenChange={open => !open && setDeleting(null)}
        open={deleting !== null}
        title={t.t('cron.deleteTitle')}
      />
    </>
  )
  return { dialogs, setEditor, setDeleting }
}

const JobActions = ({ page, job }: { readonly page: CronPageState; readonly job: CronJob }) => {
  const { t } = useServices()
  const busy = useStore(page.busy, ids => ids.has(job.id))
  const current = useStore(page.jobs.state, state => state.value?.live?.find(run => run.id === job.id))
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
      <PanelAction
        disabled={busy}
        icon={paused ? 'play' : 'debug-pause'}
        onClick={() => void page.setEnabled(job, paused)}
      >
        {paused ? t.t('cron.resumeTitle') : t.t('cron.pauseTitle')}
      </PanelAction>
      <PanelAction disabled={busy || !!current} icon="zap" onClick={() => void page.run(job)} primary>
        {t.t('cron.triggerNow')}
      </PanelAction>
    </div>
  )
}

const JobFacts = ({ job, page }: { readonly job: CronJob; readonly page: CronPageState }) => {
  const { t } = useServices()
  const saved = useStore(page.jobs.state, state => state.value?.options?.find(row => row.id === job.id))
  const overdue = job.next_run_at !== null && job.enabled && job.next_run_at * 1000 < Date.now()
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
}

const ScheduledJobs = ({ page, target }: JobsProps) => {
  const { t } = useServices()
  const state = useStore(page.jobs.state)
  const outcome = useStore(page.outcome)
  const jobs = state.value?.jobs ?? NONE
  const { dialogs, setEditor, setDeleting } = useJobDialogs(page)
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
        {current === null && <Outcome outcome={outcome} />}
        {body}
      </div>
      {dialogs}
    </OverlayFrame>
  )
}

/** The portal's Routines page: the routines as cards, each with its actions. */
const Routines = ({ page, target }: JobsProps) => {
  const { t } = useServices()
  const state = useStore(page.jobs.state)
  const outcome = useStore(page.outcome)
  const jobs = state.value?.jobs ?? NONE
  const destination = useRef<HTMLElement>(null)
  const named = jobs.some(job => job.id === target)
  useEffect(() => {
    if (named) destination.current?.focus()
  }, [named])
  const { dialogs, setEditor, setDeleting } = useJobDialogs(page)
  const create = () => setEditor({ mode: 'create', blueprint: null })
  const newRoutine = (
    <button className="routines-new" onClick={create} type="button">
      <Codicon name="add" />
      {t.t('cron.newCron')}
    </button>
  )
  return (
    <OverlayFrame closeLabel={t.t('cron.close')} hideClose>
      <div className="panel">
        {state.value === null && state.status === 'failed' ? (
          <>
            <PageHeader title={t.t('cron.title')} />
            <div className="panel-empty-card">
              <EmptyState
                action={
                  <button className="routines-new" onClick={() => void page.reload()} type="button">
                    {t.t('common.retry')}
                  </button>
                }
                title={t.t('cron.failedLoad')}
              />
            </div>
          </>
        ) : jobs.length === 0 ? (
          <>
            <PageHeader title={t.t('cron.title')} />
            <Outcome outcome={outcome} />
            {state.value !== null && (
              <div className="panel-empty-card">
                <EmptyState
                  action={newRoutine}
                  description={t.t('features.routines.emptyDescription')}
                  title={t.t('cron.emptyTitleNew')}
                />
              </div>
            )}
          </>
        ) : (
          <>
            <PageHeader
              actions={newRoutine}
              description={t.t('features.routines.emptyDescription')}
              title={t.t('cron.title')}
            />
            <Outcome outcome={outcome} />
            <div className="routines-list">
              {jobs.map(job => (
                <article
                  aria-label={jobTitle(job)}
                  className="routines-card"
                  key={job.id}
                  ref={job.id === target ? destination : null}
                  tabIndex={job.id === target ? -1 : undefined}
                >
                  <div className="routines-card-head">
                    <span aria-hidden className="cron-dot" data-state={jobState(job)} />
                    <h2>{jobTitle(job)}</h2>
                    <PanelPill tone={STATE_TONE[jobState(job)]}>{t.t(STATE_LABEL[jobState(job)])}</PanelPill>
                    <JobActions job={job} page={page} />
                    <button
                      aria-label={t.t('cron.edit')}
                      className="routines-icon"
                      onClick={() => setEditor({ mode: 'edit', job })}
                      type="button"
                    >
                      <Codicon name="edit" />
                    </button>
                    <button
                      aria-label={t.t('common.delete')}
                      className="routines-icon"
                      onClick={() => setDeleting(job)}
                      type="button"
                    >
                      <Codicon name="trash" />
                    </button>
                  </div>
                  <JobFacts page={page} job={job} />
                  {job.prompt !== '' && <p className="routines-prompt">{job.prompt}</p>}
                  <History page={page} id={job.id} expanded={target === job.id} />
                </article>
              ))}
            </div>
          </>
        )}
      </div>
      {dialogs}
    </OverlayFrame>
  )
}
