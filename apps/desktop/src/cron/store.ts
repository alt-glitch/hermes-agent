/**
 * The scheduled jobs page's state: the jobs as the server last listed them, the job each write is
 * running on, and what the last write came to. Every write goes to the server and the list is read
 * again after it, whatever it answered: the page never shows a job the server does not have, and a
 * pause shows paused only once the server says so. One write per job at a time.
 */

import {
  RpcError,
  type CronJob,
  type CronJobId,
  type CronJobs,
  type SaveCronJob,
  type WireClient,
} from '@hermes/wire'

import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore } from '../core/store'
import type { Translator } from '../i18n/load'
import type { PageOutcome } from '../overlay/panel'
import { jobTitle } from './model'

export interface CronPage {
  readonly jobs: Resource<CronJobs>
  /** The jobs a write is running on (their controls wait). */
  readonly busy: ReadStore<ReadonlySet<CronJobId>>
  readonly outcome: ReadStore<PageOutcome | null>
  reload(): Promise<void>
  /** Create (`id: null`) or update a job; resolves with the server's job, rejects with its words. */
  save(job: SaveCronJob): Promise<CronJob>
  setEnabled(job: CronJob, enabled: boolean): Promise<void>
  remove(job: CronJob): Promise<void>
  /** Run now: the server queues it for the home's scheduler. */
  run(job: CronJob): Promise<void>
}

const SCOPE = 'cron'

/** The server's own words for a refusal (`unsupported`: no scheduler; `conflict`: run skipped). */
const said = (error: unknown): string =>
  error instanceof RpcError || error instanceof Error ? error.message : ''

export const createCronPage = (deps: {
  readonly client: () => Promise<WireClient>
  readonly t: Translator
}): CronPage => {
  const { t } = deps
  const jobs = createResource(async () => (await deps.client()).call('cron.list'))
  const busy = createStore<ReadonlySet<CronJobId>>(new Set())
  const outcome = createStore<PageOutcome | null>(null)
  const reload = () => jobs.load(SCOPE)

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
    jobs,
    busy,
    outcome,
    reload,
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
            id: job.id,
            name: job.name,
            schedule: job.schedule,
            prompt: job.prompt,
            deliver: job.deliver,
            enabled,
          }),
        enabled ? t.t('cron.resumed') : t.t('cron.paused'),
        t.t('cron.failedUpdate'),
      ),
    remove: job =>
      write(
        job,
        client => client.call('cron.delete', { id: job.id }),
        t.t('cron.deleted'),
        t.t('cron.failedDelete'),
      ),
    run: job =>
      write(
        job,
        client => client.call('cron.run', { id: job.id }),
        t.t('cron.triggered'),
        t.t('cron.failedTrigger'),
      ),
  }
}
