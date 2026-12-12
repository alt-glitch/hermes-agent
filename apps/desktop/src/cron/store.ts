/**
 * The scheduled jobs page's state: the jobs as the server last listed them, the job each write is
 * running on, and what the last write came to. Every write goes to the server and the list is read
 * again after it, whatever it answered: the page never shows a job the server does not have, and a
 * pause shows paused only once the server says so. One write per job at a time.
 */

import {
  RpcError,
  type CronBlueprints,
  type CronHistory,
  type CronJob,
  type CronJobId,
  type CronJobRef,
  type CronJobs,
  type SaveCronJob,
  type ScheduleBlueprint,
  type WireClient,
} from '@hermes/wire'

import { createResource, type Resource, type ResourceState } from '../core/latest'
import { createStore, type ReadStore } from '../core/store'
import type { Translator } from '../i18n/load'
import type { PageOutcome } from '../overlay/panel'
import { jobTitle, runIssue } from './model'

export interface CronPage {
  readonly profile: string
  client(): Promise<WireClient>
  readonly jobs: Resource<CronJobs>
  readonly listing: ReadStore<ResourceState<CronJobs>>
  /** Keep the exact revision displayed when a dialog or menu opened, across polling. */
  reference(job: CronJob): CronJobRef
  readonly templates: Resource<CronBlueprints>
  /** The jobs a write is running on (their controls wait). */
  readonly busy: ReadStore<ReadonlySet<CronJobId>>
  readonly triggering: ReadStore<ReadonlySet<CronJobId>>
  readonly outcome: ReadStore<PageOutcome | null>
  reload(): Promise<void>
  loadTemplates(): Promise<void>
  instantiate(input: ScheduleBlueprint): Promise<CronJob>
  watch(): () => void
  /** Create (`id: null`) or update a job; resolves with the server's job, rejects with its words. */
  save(job: SaveCronJob): Promise<CronJob>
  setEnabled(job: CronJob, enabled: boolean): Promise<void>
  /** Run now: the server queues it for the home's scheduler. */
  run(job: CronJob, mode?: 'resume'): Promise<void>
  stop(job: CronJob, execution: string): Promise<void>
}

const SCOPE = 'cron'

/** The endpoint returns the newest N attempts. Growing N keeps the same routine's
 * previous rows visible even when a poll supersedes a request or the read fails. */
export const createRunHistory = (read: (limit: number) => Promise<CronHistory>) => {
  let limit = 20
  const runs = createResource(() => read(limit))
  const load = () => runs.load(SCOPE)
  const canGrow = () => {
    const page = runs.state.get()
    return page.status === 'ready' && page.value.runs.length === limit && limit < 100
  }
  const more = async () => {
    if (!canGrow()) return
    limit += 20
    await load()
  }
  return { state: runs.state, load, canGrow, more }
}

/** The scheduler clears manual_run_at as it claims the run. Allow two ticks
 * for a sleeping scheduler, then enable a retry instead of blocking forever. */
export const queued = (stamp: number | null | undefined, now = Date.now()): boolean =>
  typeof stamp === 'number' && Math.abs(now - stamp * 1000) < 120_000

/** The server's own words for a refusal (`unsupported`: no scheduler; `conflict`: run skipped). */
const said = (error: unknown): string =>
  error instanceof RpcError || error instanceof Error ? error.message : ''

export const createCronPage = (deps: {
  readonly profile: string
  readonly client: () => Promise<WireClient>
  /** A peer can be listed through this machine's gateway before its own agent is started. */
  readonly overview?: () => Promise<CronJobs>
  readonly t: Translator
}): CronPage => {
  const { t } = deps
  const revisions = new WeakMap<CronJob, string>()
  const reference = (job: CronJob): CronJobRef => {
    const revision = revisions.get(job)
    return revision ? { id: job.id, revision } : { id: job.id }
  }
  const jobs = createResource<CronJobs>(async () => {
    const list = deps.overview ? await deps.overview() : await (await deps.client()).call('cron.list')
    const running = new Set(list.live?.map(row => row.id))
    const versions = new Map(list.options?.map(row => [row.id, row.revision]))
    return {
      ...list,
      jobs: list.jobs.map(job => {
        const displayed = running.has(job.id)
          ? Object.assign({}, job, { last_status: 'running' as const })
          : job
        const version = versions.get(job.id)
        if (version) revisions.set(displayed, version)
        return displayed
      }),
    }
  })
  // Keep the last answer, including its recovery action, throughout a background poll.
  const listing = createStore(jobs.state.get())
  jobs.state.subscribe(() => {
    const current = jobs.state.get()
    if (current.status !== 'loading') listing.set(current)
  })
  const templates = createResource<CronBlueprints>(async () => (await deps.client()).call('cron.blueprints'))
  const loadTemplates = () => templates.load(SCOPE)
  const busy = createStore<ReadonlySet<CronJobId>>(new Set())
  const outcome = createStore<PageOutcome | null>(null)
  const stopping = new Map<CronJobId, { readonly execution: string; readonly job: CronJob }>()
  const triggering = createStore<ReadonlySet<CronJobId>>(new Set())
  const pending = new Map<CronJobId, { job: CronJob; accepted: number; message: PageOutcome }>()
  const release = (id: CronJobId) => {
    pending.delete(id)
    triggering.update(ids => {
      const next = new Set(ids)
      next.delete(id)
      return next
    })
  }
  const reload = async () => {
    await jobs.load(SCOPE)
    const current = jobs.state.get()
    if (current.status !== 'ready') return
    // cron.run only enqueues a request. A successful trigger needs the scheduler's
    // result and the freshly persisted job revision, so the next action sees it.
    for (const [id, request] of pending) {
      if (current.value.live?.some(attempt => attempt.id === id)) continue
      const latest = current.value.jobs.find(row => row.id === id)
      const saved = current.value.options?.find(row => row.id === id)
      const finished =
        latest &&
        !queued(saved?.queued_at) &&
        latest.last_run_at !== null &&
        latest.last_run_at !== request.job.last_run_at
      if (latest && !finished && queued(request.accepted)) continue
      release(id)
      if (outcome.get() !== request.message || stopping.has(id)) continue
      if (!latest) {
        outcome.set(null)
        continue
      }
      const detail = jobTitle(latest)
      const issue = runIssue(latest, saved)
      if (!finished) outcome.set({ tone: 'error', title: t.t('cron.failedTrigger'), detail })
      else if (issue === 'error')
        outcome.set({
          tone: 'error',
          title: t.t('features.routines.banner.failed.last'),
          detail: saved?.last_error ? detail + ' · ' + saved.last_error.slice(0, 200) : detail,
        })
      else if (issue === 'delivery')
        outcome.set({
          tone: 'error',
          title: t.t('features.routines.banner.notDelivered.last'),
          detail,
        })
      else
        outcome.set({
          tone: 'success',
          title: t.t(saved?.cancelled ? 'cron.control.stopped' : 'cron.triggered'),
          detail,
        })
    }
    await Promise.all(
      Array.from(stopping, async ([id, target]) => {
        if (current.value.live?.some(item => item.execution === target.execution)) return
        try {
          const { runs } = await (await deps.client()).call('cron.history', { id })
          if (target !== stopping.get(id)) return
          const attempt = runs.find(run => run.execution === target.execution)
          if (attempt?.status === 'claimed' || attempt?.status === 'running') return
          if (!attempt) return
          const stopped = attempt.status === 'cancelled'
          outcome.set({
            tone: 'success',
            title: t.t(stopped ? 'cron.control.stopped' : 'cron.control.finishedFirst'),
            detail: jobTitle(target.job),
          })
          stopping.delete(id)
        } catch {
          // A disconnected gateway cannot confirm that the targeted attempt finished.
        }
      }),
    )
  }

  const watch = () => {
    let closed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const schedule = () => {
      clearTimeout(timer)
      const current = jobs.state.get()
      if (closed || current.status === 'loading') return
      const fast =
        stopping.size ||
        current.value?.live?.length ||
        triggering.get().size ||
        current.value?.options?.some(row => queued(row.queued_at))
      timer = setTimeout(() => void reload(), fast ? 1500 : 8000)
    }
    const unsubscribe = jobs.state.subscribe(schedule)
    void reload()
    if (!deps.overview) void loadTemplates()
    return () => {
      closed = true
      unsubscribe()
      clearTimeout(timer)
    }
  }

  const mark = (id: CronJobId, on: boolean): void =>
    busy.update(current => {
      const next = new Set(current)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })

  /** One write on a job: report it in main's words, then read the list again. */
  const write = async (
    job: CronJob,
    action: (client: WireClient) => Promise<unknown>,
    done: string,
    failed: string,
  ): Promise<void> => {
    if (busy.get().has(job.id)) return
    mark(job.id, true)
    try {
      await action(await deps.client())
      outcome.set({ tone: 'success', title: done, detail: jobTitle(job) })
    } catch (error) {
      outcome.set({ tone: 'error', title: failed, detail: said(error) })
    } finally {
      mark(job.id, false)
      await reload()
    }
  }

  return {
    profile: deps.profile,
    client: deps.client,
    jobs,
    listing,
    reference,
    busy,
    triggering,
    outcome,
    reload,
    templates,
    loadTemplates,
    instantiate: async input => {
      try {
        const saved = await (await deps.client()).call('cron.instantiate', input)
        outcome.set({ tone: 'success', title: t.t('cron.blueprints.scheduled'), detail: jobTitle(saved) })
        return saved
      } finally {
        await reload()
      }
    },
    watch,
    save: async job => {
      try {
        const saved = await (await deps.client()).call('cron.save', job)
        outcome.set({
          tone: 'success',
          title: job.id === null ? t.t('cron.created') : t.t('cron.updated'),
          detail: jobTitle(saved),
        })
        return saved
      } finally {
        await reload()
      }
    },
    setEnabled: (job, enabled) =>
      write(
        job,
        client =>
          client.call('cron.save', {
            ...reference(job),
            name: job.name,
            schedule: job.schedule,
            prompt: job.prompt,
            deliver: job.deliver,
            enabled,
          }),
        enabled ? t.t('cron.resumed') : t.t('cron.paused'),
        t.t('cron.failedUpdate'),
      ),
    run: async (job, mode) => {
      const stamp = jobs.state.get().value?.options?.find(item => item.id === job.id)?.queued_at
      if (busy.get().has(job.id) || triggering.get().has(job.id) || queued(stamp)) return
      triggering.update(ids => new Set(ids).add(job.id))
      mark(job.id, true)
      try {
        await (await deps.client()).call('cron.run', { ...reference(job), resume: mode === 'resume' })
        const message: PageOutcome = { tone: 'success', title: t.t('cron.queuedRun'), detail: jobTitle(job) }
        pending.set(job.id, { job, accepted: Date.now() / 1000, message })
        outcome.set(message)
      } catch (error) {
        release(job.id)
        outcome.set({ tone: 'error', title: t.t('cron.failedTrigger'), detail: said(error) })
      } finally {
        mark(job.id, false)
        await reload()
      }
    },
    stop: async (job, execution) => {
      if (busy.get().has(job.id)) return
      mark(job.id, true)
      try {
        const result = await (await deps.client()).call('cron.cancel', { id: job.id, execution })
        if (result.requested) stopping.set(job.id, { job, execution })
        outcome.set({
          tone: 'success',
          title: t.t(result.requested ? 'cron.control.stopping' : 'cron.control.finishedFirst'),
          detail: jobTitle(job),
        })
      } catch (error) {
        outcome.set({ tone: 'error', title: t.t('cron.control.failedStop'), detail: said(error) })
      } finally {
        mark(job.id, false)
        await reload()
      }
    },
  }
}
