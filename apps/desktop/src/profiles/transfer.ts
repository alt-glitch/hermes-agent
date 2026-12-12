/** Local native pickers and the local daemon share a filesystem. No archive bytes cross the renderer. */
import { RpcError } from '@hermes/wire'

import type { Services } from '../app/services'
import { createStore } from '../core/store'
import { appearanceFor, importAppearance } from './appearance'

const FILTERS = [{ name: 'Hermes profile', extensions: ['tar.gz', 'tgz'] }]
interface PendingImport {
  readonly archive: string
  readonly reason: string
}

export const createProfileTransfer = (services: Services, newChat: (profile: string) => void) => {
  const { backends, bridge, profiles, prefs, toasts, t } = services
  const pending = createStore<PendingImport | null>(null)
  const fail = (title: string, error: unknown) =>
    toasts.show({ kind: 'error', title, message: error instanceof Error ? error.message : String(error) })

  const pickExport = async (target?: string): Promise<void> => {
    const viewed = services.chat.get()
    const active = viewed.kind === 'session' ? viewed.owner?.profile : services.workspace.draftProfile.get()
    const name = target ?? active ?? backends.home()
    try {
      const destination = await bridge.invoke('dialog.save', {
        defaultName: name + '.tar.gz',
        filters: FILTERS,
      })
      if (destination === null) return
      const desktop = appearanceFor(prefs.get(), name, services.look.get().shell === 'portal')
      const result = await (await backends.client()).call('profiles.export', { name, destination, desktop })
      toasts.show({ kind: 'success', title: t.t('profiles.exported'), message: result.archive })
    } catch (error) {
      fail(t.t('profiles.failedExport'), error)
    }
  }

  const install = async (archive: string, name?: string): Promise<void> => {
    const client = await backends.client()
    const result = await client.call('profiles.import', { archive, name: name ?? null })
    pending.set(null)
    // Publication already succeeded. Never ask to retry an import on a preferences failure.
    const changes = importAppearance(prefs.get(), result.name, result.desktop)
    if (Object.keys(changes).length > 0) {
      try {
        await services.writePrefs(changes)
      } catch (error) {
        fail(t.t('profiles.imported'), error)
      }
    }
    await profiles.load(backends.home())
    toasts.show({ kind: 'success', title: t.t('profiles.imported'), message: result.name })
    newChat(result.name)
  }

  const pickImport = async (): Promise<void> => {
    try {
      const [file] = await bridge.invoke('dialog.open', {
        mode: 'files',
        multiple: false,
        filters: FILTERS,
        title: t.t('profiles.importProfile'),
      })
      if (file === undefined) return
      try {
        await install(file.path)
      } catch (error) {
        if (!(error instanceof RpcError && error.kind === 'conflict')) throw error
        pending.set({ archive: file.path, reason: error.message })
      }
    } catch (error) {
      fail(t.t('profiles.failedImport'), error)
    }
  }

  return { pending, pickExport, pickImport, install }
}

export type ProfileTransfer = ReturnType<typeof createProfileTransfer>
