/**
 * Export, import and reset of the scoped profile's config, on Advanced.
 * Export saves the config as JSON where the user picks. Import reads such
 * a file and writes each value it holds through `config.set` (one change set, so the server
 * validates it whole); reset asks first, then writes every schema default the config differs from.
 */

import type { Json, JsonObject } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import { pick } from './store'
import { importFile } from './config-file'

const decode = (base64: string): string =>
  new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(atob(base64), c => c.charCodeAt(0)))

const JSON_FILES = [{ name: 'JSON', extensions: ['json'] }]

export const useConfigTransfer = () => {
  const { bridge, backends, settings, t, toasts } = useServices()
  const profile = useStore(settings.scope)
  const [reset, setReset] = useState<{ profile: string; revision: string } | null>(null)
  const current = () => {
    const snapshot = settings.config(profile).state.get().value
    if (!snapshot) throw new Error(t.t('settings.config.failedLoad'))
    return snapshot
  }
  const run = (title: string, action: () => Promise<void>) => () => {
    void action().catch((error: unknown) => {
      toasts.show({ kind: 'error', title, message: error instanceof Error ? error.message : String(error) })
    })
  }
  const changeAll = async (changes: JsonObject, revision: string): Promise<void> => {
    if (Object.keys(changes).length === 0) return
    const client = await backends.client(profile)
    await client.call('config.set', { changes, revision })
    await settings.config(profile).load(profile)
  }
  const exportConfig = async (): Promise<void> => {
    const snapshot = await (await backends.client(profile)).call('config.get', {})
    const path = await bridge.invoke('dialog.save', {
      defaultName: 'hermes-config.json',
      filters: JSON_FILES,
    })
    if (path !== null)
      await bridge.invoke('file.write', { path, text: `${JSON.stringify(snapshot.values, null, 2)}\n` })
  }
  const importConfig = async (): Promise<void> => {
    const imported = await importFile(
      current(),
      async () => {
        const [file] = await bridge.invoke('dialog.open', {
          mode: 'files',
          multiple: false,
          filters: JSON_FILES,
        })
        if (!file) return null
        return decode((await bridge.invoke('file.read', { path: file.path })).base64)
      },
      changeAll,
      t.t('settings.config.invalidJson'),
    )
    if (imported) toasts.show({ kind: 'success', message: t.t('settings.config.imported') })
  }
  const resetConfig = async (): Promise<void> => {
    const schema = settings.schema.state.get().value
    if (!reset || reset.profile !== profile || settings.scope.get() !== profile || !schema)
      throw new Error(t.t('settings.resetFailed'))
    const snapshot = current()
    const changes: Record<string, Json> = {}
    for (const field of schema.values()) {
      const stored = pick(snapshot.values, field.key)
      if (stored !== undefined && JSON.stringify(stored) !== JSON.stringify(field.default))
        changes[field.key] = field.default
    }
    await changeAll(changes, reset.revision)
  }
  return {
    exportConfig: run(t.t('settings.exportFailed'), exportConfig),
    importConfig: run(t.t('settings.importConfig'), importConfig),
    askReset: () => {
      const snapshot = settings.config(profile).state.get().value
      if (snapshot) setReset({ profile, revision: snapshot.revision })
      else toasts.show({ kind: 'error', message: t.t('settings.config.failedLoad') })
    },
    confirming: reset?.profile === profile,
    setConfirming: (open: boolean) => {
      if (!open) setReset(null)
    },
    resetConfig,
  }
}

/** The confirmation reset asks for, drawn wherever the reset button is. */
export const ResetConfirm = ({ transfer }: { readonly transfer: ReturnType<typeof useConfigTransfer> }) => {
  const { t } = useServices()
  return (
    <ConfirmDialog
      busyLabel={t.t('settings.resetToDefaults')}
      confirmLabel={t.t('settings.resetToDefaults')}
      description={t.t('settings.resetConfirm')}
      failedLabel={t.t('settings.resetFailed')}
      onConfirm={transfer.resetConfig}
      onOpenChange={transfer.setConfirming}
      open={transfer.confirming}
      title={t.t('settings.resetToDefaults')}
    />
  )
}
