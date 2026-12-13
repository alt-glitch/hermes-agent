/**
 * The Local Models page's state for one profile (main's `store/local-runtime-jobs.ts`, on this app's
 * store and wire): the server's status, the hardware, the priced catalog and the jobs, read through
 * `local_models.*`. Status is re-read every two seconds while the page is open; jobs every 700 ms
 * while one runs and every three seconds while one is paused, and not at all when none is active.
 * A job that settles while the page watches is announced once, and the status and catalog are read
 * again so the rows follow it.
 */

import type { LocalCatalogModel, LocalHardware, LocalJob, LocalModelsStatus, WireClient } from '@hermes/wire'

import { createStore, NONE, type ReadStore } from '../../core/store'
import type { Translator } from '../../i18n/load'
import type { Toasts } from '../../notify/toasts'

export interface LocalModelsView {
  readonly status: LocalModelsStatus | null
  readonly hardware: LocalHardware | null
  readonly catalog: readonly LocalCatalogModel[] | null
  readonly jobs: readonly LocalJob[]
  readonly failure: string | null
}

export interface LocalModels {
  readonly view: ReadStore<LocalModelsView>
  readonly client: () => Promise<WireClient>
  /** Start reading; the returned function stops every timer. */
  open(): () => void
  /** Read status and catalog again (a file changed on disk, a job settled). */
  refresh(): void
  /** Read the jobs now and keep reading while one is active; *started* is a job this page just began. */
  watch(started?: string | null): void
}

const STATUS_POLL_MS = 2_000
const RUNNING_POLL_MS = 700
const PAUSED_POLL_MS = 3_000

/** Still on its way, or parked mid-way: a paused download keeps its row. */
export const isActive = (status: LocalJob['status']): boolean => status === 'running' || status === 'paused'

export const createLocalModels = ({
  client,
  t,
  toasts,
  onQuickstartDone,
}: {
  readonly client: () => Promise<WireClient>
  readonly t: Translator
  readonly toasts: Toasts
  /** A setup this page watched finish (main lands the user on a new chat). */
  readonly onQuickstartDone: () => void
}): LocalModels => {
  const view = createStore<LocalModelsView>({
    status: null,
    hardware: null,
    catalog: null,
    jobs: NONE,
    failure: null,
  })
  const patch = (next: Partial<LocalModelsView>): void => view.update(current => ({ ...current, ...next }))
  const fail = (error: unknown): void =>
    patch({ failure: error instanceof Error ? error.message : String(error) })
  let open = false
  let statusTimer: ReturnType<typeof setTimeout> | null = null
  let jobsTimer: ReturnType<typeof setTimeout> | null = null
  let jobsInFlight = false
  let jobsAgain = false
  // Event detection, not value mirroring: only ids this page saw active may announce their end.
  let active = new Set<string>()
  const seenQuickstarts = new Set<string>()
  const announced = new Set<string>()

  const readStatus = async (): Promise<void> => {
    const wire = await client()
    const status = await wire.call('local_models.status')
    if (open) patch({ status, failure: null })
  }

  const readCatalog = async (): Promise<void> => {
    const wire = await client()
    const [catalog, hardware] = await Promise.all([
      wire.call('local_models.catalog'),
      wire.call('local_models.hardware'),
    ])
    if (open) patch({ catalog: catalog.models, hardware })
  }

  const pollStatus = (): void => {
    if (!open) return
    void readStatus()
      .catch(fail)
      .finally(() => {
        if (open) statusTimer = setTimeout(pollStatus, STATUS_POLL_MS)
      })
  }

  const announce = (job: LocalJob): void => {
    const title = t.t('settings.localModels.title')
    if (job.status === 'done') {
      const message =
        job.kind === 'model-download'
          ? t.t('settings.localModels.downloadDoneToast', { model: job.target })
          : job.kind === 'model-activate'
            ? t.t('settings.localModels.activateDoneToast', { model: job.target })
            : job.kind === 'quickstart'
              ? t.t('settings.localModels.quickstartDoneToast', { model: job.target })
              : t.t('settings.localModels.installDoneToast')
      toasts.show({ kind: 'success', title, message })
      return
    }
    const what =
      job.kind === 'model-download'
        ? t.t('settings.localModels.downloadFailed', { model: job.target })
        : job.kind === 'model-activate'
          ? t.t('settings.localModels.activateFailed', { model: job.target })
          : job.kind === 'quickstart'
            ? t.t('settings.localModels.quickstartFailed')
            : t.t('settings.localModels.installFailed')
    toasts.show({ kind: 'error', title: `${title}: ${what}`, message: job.error ?? job.detail })
  }

  const settle = (jobs: readonly LocalJob[]): void => {
    let changed = false
    for (const job of jobs) {
      if (job.kind === 'quickstart' && job.status === 'running') seenQuickstarts.add(job.job_id)
      if (isActive(job.status) || !active.has(job.job_id) || announced.has(job.job_id)) continue
      announced.add(job.job_id)
      changed = true
      announce(job)
      if (job.kind === 'quickstart' && job.status === 'done' && seenQuickstarts.delete(job.job_id))
        onQuickstartDone()
    }
    active = new Set(jobs.filter(job => isActive(job.status)).map(job => job.job_id))
    if (changed) refresh()
  }

  const pollJobs = (): void => {
    if (!open) return
    if (jobsInFlight) {
      jobsAgain = true
      return
    }
    if (jobsTimer !== null) clearTimeout(jobsTimer)
    jobsTimer = null
    jobsInFlight = true
    void client()
      .then(wire => wire.call('local_models.jobs'))
      .then(result => {
        if (!open) return undefined
        const jobs = result.jobs.toSorted((a, b) => a.job_id.localeCompare(b.job_id))
        patch({ jobs })
        settle(jobs)
        const next = jobs.some(job => job.status === 'running')
          ? RUNNING_POLL_MS
          : jobs.some(job => job.status === 'paused')
            ? PAUSED_POLL_MS
            : null
        if (next !== null) jobsTimer = setTimeout(pollJobs, next)
        return undefined
      })
      .catch(fail)
      .finally(() => {
        jobsInFlight = false
        if (jobsAgain && open) {
          jobsAgain = false
          pollJobs()
        }
      })
  }

  const refresh = (): void => {
    void readStatus().catch(fail)
    void readCatalog().catch(fail)
  }

  return {
    view,
    client,
    open: () => {
      open = true
      pollStatus()
      void readCatalog().catch(fail)
      pollJobs()
      return () => {
        open = false
        if (statusTimer !== null) clearTimeout(statusTimer)
        if (jobsTimer !== null) clearTimeout(jobsTimer)
        statusTimer = jobsTimer = null
      }
    },
    refresh,
    watch: started => {
      if (started) active.add(started)
      pollJobs()
    },
  }
}
