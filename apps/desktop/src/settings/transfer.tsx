/**
 * Export, import and reset of the scoped profile's config, as main offers them on Advanced (portal)
 * and the classic nav's foot. Export saves the config as JSON where the user picks; import reads such
 * a file and writes each value it holds through `config.set` (one change set, so the server
 * validates it whole); reset asks first, then writes every schema default the config differs from.
 */

import type { Json } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import { pick } from './store'

/** `{a: {b: 1}}` -> `{'a.b': 1}`; lists and scalars are leaves. */
export const flatten = (value: Readonly<Record<string, Json>>, prefix = ''): Record<string, Json> => {
  const out: Record<string, Json> = {}
  for (const [key, item] of Object.entries(value)) {
    const path = prefix === '' ? key : `${prefix}.${key}`
    if (item !== null && typeof item === 'object' && !Array.isArray(item))
      Object.assign(out, flatten(item as Readonly<Record<string, Json>>, path))
    else out[path] = item
  }
  return out
}

const decode = (base64: string): string =>
  new TextDecoder().decode(Uint8Array.from(atob(base64), c => c.charCodeAt(0)))

const JSON_FILES = [{ name: 'JSON', extensions: ['json'] }]

export const useConfigTransfer = () => {
  const { bridge, backends, settings } = useServices()
  const profile = useStore(settings.scope)
  const [confirming, setConfirming] = useState(false)
  const changeAll = async (changes: Record<string, Json>): Promise<void> => {
    if (Object.keys(changes).length === 0) return
    const client = await backends.client(profile)
    const revision = settings.config(profile).state.get().value?.revision ?? null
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
    const [file] = await bridge.invoke('dialog.open', { mode: 'files', multiple: false, filters: JSON_FILES })
    if (file === undefined) return
    const parsed: unknown = JSON.parse(decode((await bridge.invoke('file.read', { path: file.path })).base64))
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return
    await changeAll(flatten(parsed as Record<string, Json>))
  }
  const resetConfig = async (): Promise<void> => {
    const schema = settings.schema.state.get().value
    const current = settings.config(profile).state.get().value
    if (schema === null || current === null) return
    const changes: Record<string, Json> = {}
    for (const field of schema.values()) {
      const stored = pick(current.values, field.key)
      if (stored !== undefined && JSON.stringify(stored) !== JSON.stringify(field.default))
        changes[field.key] = field.default
    }
    await changeAll(changes)
  }
  return {
    exportConfig,
    importConfig,
    askReset: () => setConfirming(true),
    confirming,
    setConfirming,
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
