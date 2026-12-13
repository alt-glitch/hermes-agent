/** The engine: install it, update it, turn the local server on and off (main's `local-models-runtime-section.tsx`). */

import type { LocalJob, LocalModelsStatus } from '@hermes/wire'
import {
  IconBolt,
  IconCircleCheck,
  IconDownload,
  IconLoader2,
  IconPlayerPause,
  IconPlayerStopFilled,
} from '@tabler/icons-react'
import { useState } from 'react'

import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import {
  runningRuntimeInstall,
  setServerRunning,
  startRuntimeInstall,
  useLocalModelsScope,
  type LocalModelsScope,
} from './context'
import { LocalModelDownloadActions, LocalModelDownloadProgress } from './download-progress'
import { ListRow, Pill, SectionFrame } from './frame'

/** A repin under the same tag (a runtime library joining the archive set) is not "a newer build". */
const updateDescription = (scope: LocalModelsScope, status: LocalModelsStatus): string =>
  status.runtime.tag === status.runtime.configured_tag
    ? scope.t.t('settings.localModels.updateSameBuildDetail', { tag: status.runtime.tag })
    : scope.t.t('settings.localModels.updateDetail', {
        next: status.runtime.configured_tag,
        current: status.runtime.tag,
      })

const Working = ({ job, label }: { readonly job: LocalJob; readonly label: string }) => (
  <ListRow
    action={<LocalModelDownloadActions job={job} />}
    below={<LocalModelDownloadProgress job={job} />}
    description={job.detail || label}
    title={
      <span className="inline-flex items-center gap-2">
        {job.status === 'paused' ? (
          <IconPlayerPause className="size-3.5" />
        ) : (
          <IconLoader2 className="size-3.5 animate-spin" />
        )}
        {label}
      </span>
    }
  />
)

export const LocalModelsRuntimeSection = ({
  status,
  jobs,
  lastError,
}: {
  readonly status: LocalModelsStatus
  readonly jobs: readonly LocalJob[]
  readonly lastError: LocalJob | undefined
}) => {
  const scope = useLocalModelsScope()
  const { t } = scope
  const [serverBusy, setServerBusy] = useState(false)
  const [installStarting, setInstallStarting] = useState(false)
  const rJob = runningRuntimeInstall(jobs)
  const { runtime } = status
  const installed = runtime.backend !== null
  const running = status.server !== null
  // Up to date = the authority (status) says the configured tag is what serves.
  const updateApplied = installed && !runtime.update_available && runtime.tag === runtime.configured_tag

  const handleServer = async (action: 'start' | 'stop'): Promise<void> => {
    setServerBusy(true)
    try {
      await setServerRunning(scope, action)
    } finally {
      setServerBusy(false)
    }
  }

  const install = async (): Promise<void> => {
    setInstallStarting(true)
    try {
      await startRuntimeInstall(scope)
    } finally {
      setInstallStarting(false)
    }
  }

  return (
    <SectionFrame
      aside={
        installed ? (
          <Pill tone="primary">
            {running
              ? t.t('settings.localModels.serverRunning')
              : t.t('settings.localModels.runtimeReady', { backend: runtime.backend ?? '' })}
          </Pill>
        ) : undefined
      }
      meta={runtime.tag}
      title={t.t('settings.localModels.runtimeTitle')}
    >
      {installed ? (
        <ListRow
          action={
            <Button
              className={cn(serverBusy && '[&_svg]:animate-spin')}
              disabled={serverBusy}
              onClick={() => void handleServer(running ? 'stop' : 'start')}
              size="sm"
              variant="outline"
            >
              {serverBusy ? <IconLoader2 /> : running ? <IconPlayerStopFilled /> : <IconBolt />}
              {t.t(running ? 'settings.localModels.stopServer' : 'settings.localModels.startServer')}
            </Button>
          }
          description={
            running
              ? t.t('settings.localModels.runtimeRunningDetail')
              : t.t('settings.localModels.runtimeInstalledDetail', {
                  tag: runtime.tag,
                  backend: runtime.backend ?? 'cpu',
                })
          }
          title={t.t('settings.localModels.runtimeInstalled')}
        />
      ) : rJob ? (
        <Working job={rJob} label={t.t('settings.localModels.installing')} />
      ) : (
        <ListRow
          action={
            <Button disabled={installStarting} onClick={() => void install()} size="sm">
              <IconDownload />
              {t.t('settings.localModels.installAction')}
            </Button>
          }
          description={t.t('settings.localModels.installDetail')}
          title={t.t('settings.localModels.installTitle')}
        />
      )}

      {runtime.update_available && !rJob && (
        <ListRow
          action={
            <Button disabled={installStarting} onClick={() => void install()} size="sm">
              <IconDownload />
              {t.t('settings.localModels.updateAction')}
            </Button>
          }
          description={updateDescription(scope, status)}
          title={t.t('settings.localModels.updateTitle')}
        />
      )}

      {rJob && installed && <Working job={rJob} label={t.t('settings.localModels.updating')} />}

      {updateApplied && (
        <ListRow
          description={t.t('settings.localModels.upToDateDetail', {
            tag: runtime.tag,
            backend: runtime.backend ?? 'cpu',
          })}
          title={
            <span className="inline-flex items-center gap-2">
              <IconCircleCheck className="size-4 text-ds-success" />
              {t.t('settings.localModels.upToDateTitle')}
            </span>
          }
        />
      )}

      {lastError?.kind === 'runtime-install' && (
        <p className="global-settings-card-body text-[0.75rem] text-destructive">{lastError.error}</p>
      )}
    </SectionFrame>
  )
}
