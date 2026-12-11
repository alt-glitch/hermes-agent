/**
 * Import profile… (the classic profile rail and the chat list's Filters menu, as in main): pick an
 * archive `hermes profile export` wrote, and the main process runs `hermes profile import` on it
 * (`profiles.importArchive`); the profile list reloads and a toast says what happened, with the
 * CLI's own words when it refused.
 */

import type { Services } from '../app/services'

const ARCHIVES = [{ name: 'Hermes profile', extensions: ['gz', 'tgz', 'zip'] }]

export const importProfileArchive = async (services: Services): Promise<void> => {
  const { bridge, t, toasts, profiles, backends } = services
  const [picked] = await bridge.invoke('dialog.open', {
    mode: 'files',
    multiple: false,
    title: t.t('profiles.importProfile'),
    filters: ARCHIVES,
  })
  if (picked === undefined) return
  const result = await bridge.invoke('profiles.importArchive', { archive: picked.path })
  if (!result.ok) {
    toasts.show({
      id: 'profile-import',
      kind: 'error',
      title: t.t('profiles.failedImport'),
      message: result.message,
    })
    return
  }
  await profiles.load(backends.home())
  toasts.show({
    id: 'profile-import',
    kind: 'success',
    title: t.t('profiles.imported'),
    message: result.profile,
  })
}
