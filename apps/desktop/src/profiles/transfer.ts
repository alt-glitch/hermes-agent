/** Local native pickers and the local daemon share a filesystem. No archive bytes cross the renderer. */
import { RpcError } from '@hermes/wire'

import type { Services } from '../app/services'
import { exportLayout, importLayout } from './portable-layout'
import { createStore } from '../core/store'
import { appearanceFor, appearancePrefs, importAppearance } from './appearance'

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
      const client = await backends.client()
      const roster = profiles.state.get().value ?? (await client.call('profiles.list'))
      const color = roster.profiles.find(profile => profile.name === name)?.color
      const desktop = appearanceFor(
        appearancePrefs(prefs.get(), services.kv),
        name,
        color ?? null,
        backends.connection,
      )
      const layout =
        backends.connection === 'local' ? exportLayout(services.workspace.layout, desktop.layout_tree) : null
      const result = await client.call('profiles.export', {
        name,
        destination,
        desktop: { ...desktop, layout_tree: layout },
      })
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
    const saved = prefs.get()
    const changes = importAppearance(
      appearancePrefs(saved, services.kv),
      result.name,
      result.desktop,
      backends.connection,
    )
    let applied = false
    const keys = Object.keys(changes)
    if (keys.length > 0) {
      try {
        await services.writePrefs(changes, Object.fromEntries(keys.map(key => [key, saved[key] ?? null])))
        applied = true
      } catch (error) {
        fail(t.t('profiles.imported'), error)
      }
    }
    await profiles.load(backends.home())
    toasts.show({ kind: 'success', title: t.t('profiles.imported'), message: result.name })
    newChat(result.name)
    // Aim side panels at the new chat, never at the previously focused session.
    if (applied && backends.connection === 'local' && result.desktop)
      importLayout(services.workspace.layout, result.desktop.layout_tree)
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
