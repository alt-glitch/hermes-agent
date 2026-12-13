/**
 * The page's scope: the profile's local-models state and what the sections need beside it. The page
 * remounts per profile, and every request inside it stays with the profile it mounted with.
 */

import type { LocalCatalogModel, LocalJob } from '@hermes/wire'
import { createContext, useContext } from 'react'

import type { Translator } from '../../i18n/load'
import type { Toasts } from '../../notify/toasts'
import type { LocalModels } from './state'
import { isActive } from './state'

export interface LocalModelsScope {
  readonly models: LocalModels
  readonly t: Translator
  readonly toasts: Toasts
  /** Ask the user before something they cannot undo (Delete). */
  readonly confirm: (title: string, run: () => Promise<void>) => void
  /** Choose a file on this machine. */
  readonly pickGguf: () => Promise<string | null>
}

export const LocalModelsContext = createContext<LocalModelsScope | null>(null)

export const useLocalModelsScope = (): LocalModelsScope => {
  const scope = useContext(LocalModelsContext)
  if (scope === null) throw new Error('useLocalModelsScope must be used inside LocalModelsContext')
  return scope
}

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error))

/** The actions below never reject: a failure becomes an error toast under the title the user would read. */
export const failed = (scope: LocalModelsScope, title: string, error: unknown): void => {
  scope.toasts.show({ kind: 'error', title, message: message(error) })
}

export const runningDownloadFor = (jobs: readonly LocalJob[], modelId: string): LocalJob | null =>
  jobs.find(job => job.kind === 'model-download' && isActive(job.status) && job.model_id === modelId) ?? null

export const runningRuntimeInstall = (jobs: readonly LocalJob[]): LocalJob | null =>
  jobs.find(job => job.kind === 'runtime-install' && isActive(job.status)) ?? null

export const startRuntimeInstall = async (scope: LocalModelsScope): Promise<void> => {
  try {
    const client = await scope.models.client()
    const started = await client.call('local_models.install_runtime', {})
    scope.models.watch(started.job_id)
  } catch (error) {
    failed(scope, scope.t.t('settings.localModels.installFailed'), error)
  }
}

export const runQuickstart = async (scope: LocalModelsScope): Promise<void> => {
  try {
    const client = await scope.models.client()
    const started = await client.call('local_models.quickstart', {})
    scope.models.watch(started.job_id)
  } catch (error) {
    failed(scope, scope.t.t('settings.localModels.quickstartFailed'), error)
  }
}

export const downloadCatalogModel = async (
  scope: LocalModelsScope,
  model: LocalCatalogModel,
): Promise<void> => {
  try {
    const client = await scope.models.client()
    const started = await client.call('local_models.download', { model_id: model.id })
    if (started.already_downloaded || !started.job_id) {
      scope.models.refresh()
      return
    }
    scope.models.watch(started.job_id)
  } catch (error) {
    failed(scope, scope.t.t('settings.localModels.downloadFailed', { model: model.display_name }), error)
  }
}

export const activateModel = async (
  scope: LocalModelsScope,
  target: string | null,
  name: string,
): Promise<void> => {
  if (!target) return
  try {
    const client = await scope.models.client()
    const started = await client.call('local_models.activate', { model_id: target })
    scope.models.watch(started.job_id)
  } catch (error) {
    failed(scope, scope.t.t('settings.localModels.activateFailed', { model: name }), error)
  }
}

export const ejectModel = async (scope: LocalModelsScope, modelId: string): Promise<void> => {
  try {
    const client = await scope.models.client()
    await client.call('local_models.eject', { model_id: modelId })
    scope.toasts.show({
      kind: 'success',
      title: scope.t.t('settings.localModels.title'),
      message: scope.t.t('settings.localModels.ejected'),
    })
    scope.models.refresh()
  } catch (error) {
    failed(scope, scope.t.t('settings.localModels.ejectFailed'), error)
  }
}

export const setServerRunning = async (scope: LocalModelsScope, action: 'start' | 'stop'): Promise<void> => {
  try {
    const client = await scope.models.client()
    await client.call('local_models.server', { action })
    scope.toasts.show({
      kind: 'success',
      title: scope.t.t('settings.localModels.title'),
      message: scope.t.t(
        action === 'stop' ? 'settings.localModels.serverStopped' : 'settings.localModels.serverStarted',
      ),
    })
    scope.models.refresh()
  } catch (error) {
    failed(
      scope,
      scope.t.t(
        action === 'stop'
          ? 'settings.localModels.serverStopFailed'
          : 'settings.localModels.serverStartFailed',
      ),
      error,
    )
  }
}

/** Delete throws for the confirm dialog to show; the toast follows success. */
export const deleteModel = async (scope: LocalModelsScope, modelId: string): Promise<void> => {
  const client = await scope.models.client()
  await client.call('local_models.delete', { model_id: modelId })
  scope.toasts.show({
    kind: 'success',
    title: scope.t.t('settings.localModels.title'),
    message: scope.t.t('settings.localModels.deleted', { model: modelId }),
  })
  scope.models.refresh()
}
