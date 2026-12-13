/** The catalog, best fit first, and the models the user added (main's `local-models-models-section.tsx`). */

import type { LocalCatalogModel, LocalJob, LocalModelsStatus } from '@hermes/wire'
import { IconSearch } from '@tabler/icons-react'

import { Button } from '../../ui/button'
import { useLocalModelsScope } from './context'
import { ListRow, SectionFrame } from './frame'
import { CatalogModelRow, SideloadedModelRow } from './model-rows'

/** Resident first, then spilled (works, slower), then too big; catalog order holds within each band. */
const fitRank = (model: LocalCatalogModel): number =>
  model.fit.kind === 'too-big' ? 2 : model.fit.start?.spilled === true ? 1 : 0

export const LocalModelsModelsSection = ({
  status,
  catalog,
  jobs,
  lastError,
}: {
  readonly status: LocalModelsStatus
  readonly catalog: readonly LocalCatalogModel[]
  readonly jobs: readonly LocalJob[]
  readonly lastError: LocalJob | undefined
}) => {
  const { t } = useLocalModelsScope()
  const hasRecommendation = catalog.some(model => model.recommended !== null)
  const sorted = catalog.toSorted((a, b) => fitRank(a) - fitRank(b))
  const known = new Set(
    catalog.flatMap(model => [
      model.downloaded?.model_id,
      model.fit.kind === 'fits' ? model.fit.model_id : null,
    ]),
  )
  return (
    <SectionFrame meta={`${catalog.length}`} title={t.t('settings.localModels.modelsTitle')}>
      {!hasRecommendation && (
        <ListRow
          action={
            <Button
              onClick={() =>
                document
                  .getElementById('local-model-browse')
                  ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
              }
              size="sm"
            >
              <IconSearch />
              {t.t('settings.localModels.noRecommendationAction')}
            </Button>
          }
          description={t.t('settings.localModels.noRecommendationDetail')}
          title={t.t('settings.localModels.noRecommendationTitle')}
        />
      )}
      <div className="grid gap-1 global-settings-card-body">
        {sorted.map(model => (
          <CatalogModelRow jobs={jobs} key={model.id} model={model} status={status} />
        ))}
        {status.models
          .filter(model => !known.has(model.id))
          .map(model => (
            <SideloadedModelRow jobs={jobs} key={model.id} model={model} status={status} />
          ))}
      </div>
      {lastError?.kind === 'model-download' && (
        <p className="global-settings-card-body text-[0.75rem] text-destructive">{lastError.error}</p>
      )}
    </SectionFrame>
  )
}
