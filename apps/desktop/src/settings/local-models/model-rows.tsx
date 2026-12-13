/**
 * A catalog model's row and a model the user added (main's `local-models-model-rows.tsx`): what it
 * costs here (the memory traffic light, the context pill), and Download / Use / Eject / Delete.
 */

import type {
  LocalCatalogModel,
  LocalJob,
  LocalModelFile,
  LocalModelsStatus,
  LocalPlacement,
} from '@hermes/wire'
import {
  IconCheck,
  IconCircleCheck,
  IconCpu,
  IconDownload,
  IconLoader2,
  IconPlayerEjectFilled,
  IconTrash,
} from '@tabler/icons-react'

import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import {
  activateModel,
  deleteModel,
  downloadCatalogModel,
  ejectModel,
  runningDownloadFor,
  useLocalModelsScope,
} from './context'
import { downloadStatusText, LocalModelDownloadActions, percentOf } from './download-progress'
import { ListRow, Pill, ProgressBar, Tip } from './frame'
import { isActive } from './state'

interface Residency {
  readonly isLoaded: boolean
  readonly isLoadingNow: boolean
  readonly livePlacement: LocalPlacement | undefined
}

const residencyOf = (status: LocalModelsStatus, modelId: string | null): Residency => {
  const residency = modelId ? status.server?.loaded[modelId] : undefined
  return {
    isLoaded: residency === 'loaded' || residency === 'ready',
    isLoadingNow: residency === 'loading',
    livePlacement: modelId ? status.server?.placement[modelId] : undefined,
  }
}

const runningActivation = (jobs: readonly LocalJob[], modelId: string | null): boolean =>
  jobs.some(job => job.kind === 'model-activate' && job.status === 'running' && job.model_id === modelId)

const anyActivationRunning = (jobs: readonly LocalJob[]): boolean =>
  jobs.some(job => job.kind === 'model-activate' && job.status === 'running')

const ResidencyPills = ({ residency }: { readonly residency: Residency }) => {
  const { t } = useLocalModelsScope()
  const { isLoaded, isLoadingNow, livePlacement } = residency
  const spilled = livePlacement?.planned?.spilled === true
  const window = livePlacement?.granted?.label ?? livePlacement?.planned?.label ?? ''
  return (
    <>
      {isLoaded && livePlacement && (
        <Tip
          label={t.t(
            spilled
              ? 'settings.localModels.placementSpilledTip'
              : 'settings.localModels.placementResidentTip',
          )}
        >
          <Pill tone={spilled ? 'warn' : 'success'}>
            <IconCpu className="mr-1 size-3" />
            {window}
            {' · '}
            {t.t(
              spilled ? 'settings.localModels.placementSpilled' : 'settings.localModels.placementResident',
            )}
          </Pill>
        </Tip>
      )}
      {isLoaded && !livePlacement && <Pill>{t.t('settings.localModels.loadedPill')}</Pill>}
      {isLoadingNow && (
        <Pill>
          <IconLoader2 className="mr-1 size-3 animate-spin" />
          {t.t('settings.localModels.loadingPill')}
        </Pill>
      )}
    </>
  )
}

const EjectModelButton = ({ modelId }: { readonly modelId: string }) => {
  const scope = useLocalModelsScope()
  return (
    <Tip label={scope.t.t('settings.localModels.ejectTip')}>
      <Button
        aria-label={scope.t.t('settings.localModels.ejectTip')}
        onClick={() => void ejectModel(scope, modelId)}
        size="icon"
        variant="ghost"
      >
        <IconPlayerEjectFilled />
      </Button>
    </Tip>
  )
}

const DeleteModelButton = ({ modelId }: { readonly modelId: string }) => {
  const scope = useLocalModelsScope()
  const label = scope.t.t('settings.localModels.deleteAction')
  return (
    <Tip label={label}>
      <Button
        aria-label={label}
        onClick={() =>
          scope.confirm(scope.t.t('settings.localModels.deleteConfirm', { model: modelId }), () =>
            deleteModel(scope, modelId),
          )
        }
        size="icon"
        variant="ghost"
      >
        <IconTrash />
      </Button>
    </Tip>
  )
}

const UseButton = ({
  jobs,
  target,
  name,
}: {
  readonly jobs: readonly LocalJob[]
  readonly target: string | null
  readonly name: string
}) => {
  const scope = useLocalModelsScope()
  const activating = runningActivation(jobs, target)
  return (
    <Button
      className={cn(activating && '[&_svg]:animate-spin')}
      disabled={anyActivationRunning(jobs)}
      onClick={() => void activateModel(scope, target, name)}
      size="sm"
    >
      {activating ? <IconLoader2 /> : <IconCheck />}
      {scope.t.t(activating ? 'settings.localModels.activating' : 'settings.localModels.useAction')}
    </Button>
  )
}

export const CatalogModelRow = ({
  model,
  status,
  jobs,
}: {
  readonly model: LocalCatalogModel
  readonly status: LocalModelsStatus
  readonly jobs: readonly LocalJob[]
}) => {
  const scope = useLocalModelsScope()
  const { t } = scope
  const dJob = runningDownloadFor(jobs, model.id)
  const anyDownloadRunning = jobs.some(job => job.kind === 'model-download' && isActive(job.status))
  const fits = model.fit.kind === 'fits' ? model.fit : null
  const activateTarget = model.downloaded?.model_id ?? fits?.model_id ?? null
  const isActiveModel = activateTarget !== null && status.active_model_id === activateTarget
  const residency = residencyOf(status, activateTarget)
  const start = fits?.start ?? null
  const spilled = start?.spilled === true
  const tooBigDetail = model.fit.kind === 'too-big' ? model.fit.detail : model.fit_summary
  return (
    <ListRow
      action={
        model.downloaded ? (
          <div className="flex items-center justify-end gap-2">
            <ResidencyPills residency={residency} />
            {isActiveModel ? (
              <Tip label={t.t('settings.localModels.activeDetail')}>
                <Pill tone="primary">
                  <IconCheck className="mr-1 size-3" />
                  {t.t('settings.localModels.activePill')}
                </Pill>
              </Tip>
            ) : (
              <UseButton jobs={jobs} name={model.display_name} target={activateTarget} />
            )}
            {residency.isLoaded && <EjectModelButton modelId={activateTarget ?? model.id} />}
            <DeleteModelButton modelId={model.downloaded.model_id} />
          </div>
        ) : dJob ? (
          <LocalModelDownloadActions job={dJob} />
        ) : (
          <Button
            disabled={!fits || anyDownloadRunning || status.runtime.backend === null}
            onClick={() => void downloadCatalogModel(scope, model)}
            size="sm"
            variant="outline"
          >
            <IconDownload />
            {t.t('settings.localModels.downloadAction', { size: model.size_label })}
          </Button>
        )
      }
      below={
        dJob ? (
          <div className="mt-2 grid gap-1">
            <ProgressBar paused={dJob.status === 'paused'} percent={percentOf(dJob)} />
            <p className="text-[0.68rem] text-muted-foreground">{downloadStatusText(dJob, t)}</p>
          </div>
        ) : undefined
      }
      description={
        <>
          {model.description}
          <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {/* Memory, the traffic light: green runs fully on the GPU, amber spills to system RAM
                (works, slower), red does not fit this machine. The prose lives in the tooltip. */}
            {!fits ? (
              <Tip label={tooBigDetail}>
                <Pill tone="destructive">
                  <IconCpu className="mr-1 size-3" />
                  {t.t('settings.localModels.pillTooBig')}
                </Pill>
              </Tip>
            ) : spilled ? (
              <Tip label={fits.reason}>
                <Pill tone="warn">
                  <IconCpu className="mr-1 size-3" />
                  {t.t('settings.localModels.pillUsesRam')}
                </Pill>
              </Tip>
            ) : (
              <Tip label={fits.reason}>
                <Pill tone="success">
                  <IconCpu className="mr-1 size-3" />
                  {t.t('settings.localModels.pillFitsGpu')}
                </Pill>
              </Tip>
            )}
            {/* Context, one pill: green "Full" only when the whole window is resident on the GPU
                (a big window served from RAM is slow); anything starting lower reads "Up to". */}
            {start &&
              (start.window >= model.native_context ? (
                <Tip label={t.t('settings.localModels.pillFullContextTip')}>
                  <Pill tone={spilled ? 'muted' : 'success'}>
                    {t.t('settings.localModels.pillFullContext', { max: model.native_context_label })}
                  </Pill>
                </Tip>
              ) : (
                <Tip label={t.t('settings.localModels.pillGrowsTip')}>
                  <Pill>{t.t('settings.localModels.pillUpTo', { max: model.native_context_label })}</Pill>
                </Tip>
              ))}
            {!fits && (
              <Pill>{t.t('settings.localModels.pillUpTo', { max: model.native_context_label })}</Pill>
            )}
            {model.vision && <Pill>{t.t('settings.localModels.pillVision')}</Pill>}
          </span>
          {isActiveModel && !residency.isLoaded && !residency.isLoadingNow && status.server !== null && (
            <span className="mt-0.5 block text-(--ui-text-tertiary)">
              {t.t('settings.localModels.activeNotLoaded')}
            </span>
          )}
        </>
      }
      title={
        <span className="inline-flex items-center gap-2">
          {model.display_name}
          {model.recommended && (
            // The why, straight from the resolver: the branch that picked this model.
            <Tip label={t.t(`settings.localModels.recommendedReason.${model.recommended}`)}>
              <Pill tone="primary">{t.t('settings.localModels.recommended')}</Pill>
            </Tip>
          )}
        </span>
      }
    />
  )
}

export const SideloadedModelRow = ({
  model,
  status,
  jobs,
}: {
  readonly model: LocalModelFile
  readonly status: LocalModelsStatus
  readonly jobs: readonly LocalJob[]
}) => {
  const { t } = useLocalModelsScope()
  const isActiveModel = status.active_model_id === model.id
  const residency = residencyOf(status, model.id)
  return (
    <ListRow
      action={
        <div className="flex items-center justify-end gap-2">
          <ResidencyPills residency={residency} />
          {isActiveModel ? (
            <Pill tone="primary">
              <IconCircleCheck className="mr-1 size-3" />
              {t.t('settings.localModels.activePill')}
            </Pill>
          ) : (
            <UseButton jobs={jobs} name={model.id} target={model.id} />
          )}
          {residency.isLoaded && <EjectModelButton modelId={model.id} />}
          <DeleteModelButton modelId={model.id} />
        </div>
      }
      description={<span>{t.t('settings.localModels.addedByYou')}</span>}
      title={
        <span className="inline-flex items-center gap-2">
          <span className="truncate font-mono text-[0.8rem]">{model.id}</span>
          <span className="text-[0.68rem] font-normal text-muted-foreground">{model.size_label}</span>
        </span>
      }
    />
  )
}
