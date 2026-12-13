/**
 * The one-click front door (main's `local-models-quickstart.tsx`): until something can be served, the
 * page leads with a hero that installs the engine, downloads this machine's pick and makes it the
 * default; the full page stays one "Let me choose" away.
 */

import type { LocalCatalogModel, LocalJob } from '@hermes/wire'
import { IconBolt, IconCircleCheck, IconCpu, IconLoader2, IconPlayerPause } from '@tabler/icons-react'
import type { ReactNode } from 'react'

import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { runQuickstart, useLocalModelsScope } from './context'
import { downloadStatusText, LocalModelDownloadActions, percentOf } from './download-progress'
import { ProgressBar, SettingsContent } from './frame'

export const LocalModelsQuickstart = ({
  header,
  job,
  heroModel,
  lastError,
  onConfigure,
}: {
  readonly header?: ReactNode
  readonly job: LocalJob | null
  readonly heroModel: LocalCatalogModel | null
  readonly lastError: LocalJob | undefined
  readonly onConfigure: () => void
}) => {
  const scope = useLocalModelsScope()
  const { t } = scope
  // The stage rail follows the job's phase: engine, model, finish.
  const phase = job?.phase ?? ''
  const stageIndex = ['starting-server', 'setting-default'].includes(phase)
    ? 2
    : phase === 'downloading'
      ? 1
      : 0
  const stages = [
    t.t('settings.localModels.quickstartStageEngine'),
    t.t('settings.localModels.quickstartStageModel'),
    t.t('settings.localModels.quickstartStageFinish'),
  ]
  return (
    <SettingsContent>
      {header}
      <div className="flex min-h-[60dvh] items-center justify-center" data-local-quickstart="">
        <div className="w-full max-w-md text-center">
          <div className="mx-auto mb-5 flex size-14 items-center justify-center rounded-2xl bg-primary/10">
            {job ? (
              job.status === 'paused' ? (
                <IconPlayerPause className="size-7 text-muted-foreground" />
              ) : (
                <IconLoader2 className="size-7 animate-spin text-primary" />
              )
            ) : (
              <IconCpu className="size-7 text-primary" />
            )}
          </div>
          <h2 className="text-lg font-semibold text-foreground">
            {job ? job.target : (heroModel?.display_name ?? '')}
          </h2>
          {job ? (
            <>
              <p className="mt-2 min-h-10 text-[0.8rem] leading-5 text-muted-foreground">
                {downloadStatusText(job, t)}
              </p>
              <div className="mt-5">
                <ProgressBar paused={job.status === 'paused'} percent={percentOf(job)} />
              </div>
              <div className="mt-5 flex items-center justify-center gap-3">
                <LocalModelDownloadActions job={job} />
              </div>
              <div className="mt-5 flex items-center justify-center gap-5">
                {stages.map((label, i) => (
                  <span
                    className={cn(
                      'inline-flex items-center gap-1.5 text-[0.72rem]',
                      i < stageIndex && 'text-(--ui-text-tertiary)',
                      i === stageIndex && 'font-medium text-foreground',
                      i > stageIndex && 'text-(--ui-text-tertiary) opacity-60',
                    )}
                    key={label}
                  >
                    {i < stageIndex ? (
                      <IconCircleCheck className="size-3.5 text-primary" />
                    ) : i === stageIndex ? (
                      <IconLoader2 className="size-3.5 animate-spin" />
                    ) : (
                      <span className="size-1.5 rounded-full bg-current" />
                    )}
                    {label}
                  </span>
                ))}
              </div>
            </>
          ) : heroModel ? (
            <>
              <p className="mt-2 text-[0.8rem] leading-5 text-muted-foreground">
                {heroModel.downloaded
                  ? t.t('settings.localModels.quickstartDetailReady', { model: heroModel.display_name })
                  : t.t('settings.localModels.quickstartDetail', {
                      model: heroModel.display_name,
                      size: heroModel.size_label,
                    })}
              </p>
              <div className="mt-6 flex items-center justify-center gap-3">
                <Button onClick={onConfigure} size="sm" variant="outline">
                  {t.t('settings.localModels.quickstartConfigure')}
                </Button>
                <Button onClick={() => void runQuickstart(scope)} size="default">
                  <IconBolt />
                  {t.t('settings.localModels.quickstartAction')}
                </Button>
              </div>
            </>
          ) : null}
          {lastError?.kind === 'quickstart' && !job && (
            <p className="mt-4 text-[0.75rem] text-destructive">{lastError.error}</p>
          )}
        </div>
      </div>
    </SettingsContent>
  )
}
