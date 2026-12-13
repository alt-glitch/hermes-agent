/**
 * Settings, Providers, Local Models (main's `local-models-settings.tsx`): run models on this machine.
 * Until something can be served (the engine and at least one model) the page leads with the setup hero;
 * otherwise the engine, this machine's memory, the catalog and the Hugging Face browser.
 */

import type { LocalJob } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { ConfirmDialog } from '../../menus/dialogs'
import { LocalModelsBrowseSection } from './browse'
import { LocalModelsContext, type LocalModelsScope } from './context'
import { LocalModelsSkeleton, SettingsContent } from './frame'
import { LocalModelsHardwareSection } from './hardware-section'
import { LocalModelsModelsSection } from './models-section'
import { LocalModelsQuickstart } from './quickstart'
import { LocalModelsRuntimeSection } from './runtime-section'
import { createLocalModels, isActive, type LocalModels } from './state'

interface Confirming {
  readonly title: string
  readonly run: () => Promise<void>
}

export const LocalModelsPage = ({ profile }: { readonly profile: string }) => {
  const services = useServices()
  const { backends, bridge, t, toasts, navigate } = services
  const [models] = useState<LocalModels>(() =>
    createLocalModels({
      client: () => backends.client(profile),
      t,
      toasts,
      // A setup flow ends at the action: a setup this page watched finish lands on a new chat.
      onQuickstartDone: () => navigate({ kind: 'new-chat' }),
    }),
  )
  const [confirming, setConfirming] = useState<Confirming | null>(null)
  useEffect(() => models.open(), [models])
  const scope: LocalModelsScope = {
    models,
    t,
    toasts,
    confirm: (title, run) => setConfirming({ title, run }),
    pickGguf: async () => {
      const [file] = await bridge.invoke('dialog.open', {
        mode: 'files',
        multiple: false,
        title: t.t('settings.localModels.sideloadTitle'),
        filters: [{ name: 'GGUF models', extensions: ['gguf'] }],
      })
      return file?.path ?? null
    },
  }
  return (
    <LocalModelsContext.Provider value={scope}>
      <LocalModelsBody models={models} />
      <ConfirmDialog
        busyLabel={t.t('settings.localModels.deleteAction')}
        confirmLabel={t.t('settings.localModels.deleteAction')}
        description={confirming?.title ?? ''}
        failedLabel={t.t('settings.localModels.deleteFailed')}
        onConfirm={async () => {
          if (confirming !== null) await confirming.run()
        }}
        onOpenChange={open => {
          if (!open) setConfirming(null)
        }}
        open={confirming !== null}
        title={t.t('settings.localModels.deleteAction')}
      />
    </LocalModelsContext.Provider>
  )
}

const LocalModelsBody = ({ models }: { readonly models: LocalModels }) => {
  const { status, hardware, catalog, jobs, failure } = useStore(models.view)
  // The hero's escape hatch: the full page (model list, browser) instead of the one-button card.
  const [configure, setConfigure] = useState(false)
  if (status === null || catalog === null) {
    return failure === null ? <LocalModelsSkeleton /> : <p role="alert">{failure}</p>
  }
  const lastError = jobs.find(job => job.status === 'error')
  const quickstartJob = jobs.find(job => job.kind === 'quickstart' && isActive(job.status)) ?? null
  const needsSetup = status.runtime.backend === null || status.models.length === 0
  // The hero is for an automatic recommendation only; a spilled model stays below, never picked silently.
  const heroModel = catalog.find(model => model.recommended !== null && model.fit.kind === 'fits') ?? null
  // An install or a download in progress needs the full page, where its row and controls live.
  const otherActiveJob = jobs.some(
    (job: LocalJob) =>
      (job.kind === 'runtime-install' || job.kind === 'model-download') && isActive(job.status),
  )
  const failedInstall = jobs.some(job => job.kind === 'runtime-install' && job.status === 'error')
  if ((quickstartJob || (needsSetup && !configure && heroModel)) && !otherActiveJob && !failedInstall) {
    return (
      <LocalModelsQuickstart
        heroModel={heroModel}
        job={quickstartJob}
        lastError={lastError}
        onConfigure={() => setConfigure(true)}
      />
    )
  }
  return (
    <SettingsContent>
      <div className="global-settings-overview">
        <LocalModelsRuntimeSection jobs={jobs} lastError={lastError} status={status} />
        <LocalModelsHardwareSection hardware={hardware} />
        <LocalModelsModelsSection catalog={catalog} jobs={jobs} lastError={lastError} status={status} />
        <LocalModelsBrowseSection jobs={jobs} />
      </div>
    </SettingsContent>
  )
}
