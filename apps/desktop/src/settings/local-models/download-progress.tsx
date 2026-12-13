/**
 * One status line and one pair of controls for every download surface (the model rows, the setup
 * hero, the browser tiles), so the three never drift apart (main's `local-model-download-progress.tsx`).
 * Each part of the line is dropped rather than guessed when it is not honestly known.
 */

import type { LocalJob } from '@hermes/wire'
import { IconLoader2, IconPlayerPause, IconPlayerPlay } from '@tabler/icons-react'
import { useState } from 'react'

import type { Translator } from '../../i18n/load'
import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { useLocalModelsScope } from './context'
import { Pill, ProgressBar } from './frame'

export const gbLabel = (bytes: number | null | undefined): string =>
  bytes === null || bytes === undefined ? '—' : `${(bytes / 2 ** 30).toFixed(1)} GB`

export const percentOf = (job: LocalJob): number | null =>
  job.transfer.total ? Math.min(100, Math.round((job.transfer.done / job.transfer.total) * 100)) : null

/** Byte rates are SI symbols in every language; the duration words are the locale's. */
export const formatSpeed = (bytesPerSec: number | null | undefined): string => {
  if (!bytesPerSec || bytesPerSec <= 0 || !Number.isFinite(bytesPerSec)) return ''
  const mb = bytesPerSec / 2 ** 20
  return mb >= 1024
    ? `${(mb / 1024).toFixed(1)} GB/s`
    : mb >= 10
      ? `${Math.round(mb)} MB/s`
      : `${mb.toFixed(1)} MB/s`
}

export const formatEta = (seconds: number | null | undefined, t: Translator): string => {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 1) return ''
  if (seconds < 60)
    return t.t('settings.localModels.downloadEtaSeconds', { count: Math.max(1, Math.round(seconds)) })
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return t.t('settings.localModels.downloadEtaMinutes', { count: minutes })
  return t.t('settings.localModels.downloadEtaHours', {
    hours: Math.floor(minutes / 60),
    minutes: minutes % 60,
  })
}

/** Quickstart counts each stage against its own plan, so bytes show only while a stage moves them. */
const QUICKSTART_DOWNLOAD_PHASES: ReadonlySet<string> = new Set([
  'downloading',
  'downloading-runtime',
  'unpacking-runtime',
  'verifying-runtime',
])

export const isDownloadPhase = (job: LocalJob): boolean =>
  job.kind === 'model-download' ||
  job.kind === 'runtime-install' ||
  (job.kind === 'quickstart' && QUICKSTART_DOWNLOAD_PHASES.has(job.phase))

/** State · bytes · speed · time left. A parked transfer keeps its counter and shows no rate. */
export const downloadStatusText = (job: LocalJob, t: Translator): string => {
  if (!isDownloadPhase(job)) return job.detail
  const parts = [
    t.t(
      job.status === 'paused'
        ? 'settings.localModels.downloadPausedLabel'
        : 'settings.localModels.downloadStatusRunning',
    ),
  ]
  const { done, total, rate } = job.transfer
  const size = total
    ? t.t('settings.localModels.downloadProgress', { done: gbLabel(done), total: gbLabel(total) })
    : done
      ? gbLabel(done)
      : ''
  if (size) parts.push(size)
  if (job.status === 'running' && rate !== null) {
    const speed = formatSpeed(rate.bytes_per_sec)
    if (speed) {
      parts.push(t.t('settings.localModels.downloadSpeed', { rate: speed }))
      const eta = formatEta(rate.eta_seconds, t)
      if (eta) parts.push(t.t('settings.localModels.downloadEta', { time: eta }))
    }
  }
  return parts.length > 1 ? parts.join(' · ') : job.detail || parts[0] || ''
}

export const LocalModelDownloadProgress = ({ job }: { readonly job: LocalJob }) => {
  const { t } = useLocalModelsScope()
  return (
    <div className="grid gap-1">
      <ProgressBar paused={job.status === 'paused'} percent={percentOf(job)} />
      <p className="text-[0.68rem] text-muted-foreground">{downloadStatusText(job, t)}</p>
    </div>
  )
}

/** Pause and Resume, gated by the server's own verdict (`can_pause`, `can_resume`); a pending pause
 *  stays visible but disabled so it never reads as gone. */
export const LocalModelDownloadActions = ({ job }: { readonly job: LocalJob }) => {
  const { models, t, toasts } = useLocalModelsScope()
  const [busy, setBusy] = useState(false)
  const send = async (kind: 'pause' | 'resume'): Promise<void> => {
    setBusy(true)
    try {
      const client = await models.client()
      // A false paused/resumed is a benign race (the job settled first): the next read decides.
      if (kind === 'pause') await client.call('local_models.pause', { job_id: job.job_id })
      else await client.call('local_models.resume', { job_id: job.job_id })
      models.watch()
    } catch (error) {
      toasts.show({
        kind: 'error',
        title:
          kind === 'pause'
            ? t.t('settings.localModels.downloadPauseFailed', { model: job.target })
            : t.t('settings.localModels.downloadResumeFailed', { model: job.target }),
        message: error instanceof Error ? error.message : String(error),
      })
    } finally {
      setBusy(false)
    }
  }
  if (job.status === 'paused') {
    return (
      <div className="flex items-center justify-end gap-2">
        <Pill tone="warn">
          <IconPlayerPause className="mr-1 size-3" />
          {t.t('settings.localModels.downloadPausedLabel')}
        </Pill>
        {job.can_resume && (
          <Button
            className={cn(busy && '[&_svg]:animate-spin')}
            disabled={busy}
            onClick={() => void send('resume')}
            size="sm"
            variant="outline"
          >
            {busy ? <IconLoader2 /> : <IconPlayerPlay />}
            {t.t('settings.localModels.downloadResumeAction')}
          </Button>
        )}
      </div>
    )
  }
  if (job.status !== 'running' || (!job.pause_requested && !job.can_pause)) return null
  if (job.pause_requested) {
    return (
      <Button className="[&_svg]:animate-spin" disabled size="sm" variant="outline">
        <IconLoader2 />
        {t.t('settings.localModels.downloadPauseAction')}
      </Button>
    )
  }
  return (
    <Button
      className={cn(busy && '[&_svg]:animate-spin')}
      disabled={busy}
      onClick={() => void send('pause')}
      size="sm"
      variant="outline"
    >
      {busy ? <IconLoader2 /> : <IconPlayerPause />}
      {t.t('settings.localModels.downloadPauseAction')}
    </Button>
  )
}
