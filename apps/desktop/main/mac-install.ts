/**
 * macOS: an app run from Downloads, the Desktop or an App Translocation folder cannot update
 * itself reliably, so the first launch there offers to move it to Applications (Electron's
 * `moveToApplicationsFolder`), once: "Keep running here" is remembered in
 * `mac-applications-guard.json`. The wording is `main`'s.
 */

import type { App, Dialog } from 'electron'
import { join } from 'node:path'
import { JsonFile } from './json-file.ts'
import type { Logger } from './log.ts'

type Location = 'app-translocation' | 'desktop-folder' | 'downloads-folder' | 'elsewhere'

export function bundleLocation(exePath: string, home: string): Location {
  if (exePath.includes('/AppTranslocation/')) return 'app-translocation'
  if (exePath.startsWith(join(home, 'Desktop') + '/')) return 'desktop-folder'
  if (exePath.startsWith(join(home, 'Downloads') + '/')) return 'downloads-folder'
  return 'elsewhere'
}

const DETAIL: Readonly<Record<Location, (name: string) => string>> = {
  'app-translocation': name =>
    `${name} is running from a temporary macOS App Translocation folder (usually because it was opened from Downloads). ` +
    `Automatic updates cannot install from here. Moving ${name} to Applications fixes this.`,
  'desktop-folder': name =>
    `${name} is running from your Desktop folder. Moving it to Applications keeps automatic updates working reliably.`,
  'downloads-folder': name =>
    `${name} is running from your Downloads folder. Moving it to Applications keeps automatic updates working reliably.`,
  elsewhere: name => `Moving ${name} to Applications keeps automatic updates working reliably.`,
}

export async function offerApplicationsFolder(deps: {
  readonly app: App
  readonly dialog: Dialog
  readonly userData: string
  readonly home: string
  readonly name: string
  readonly log: Logger
}): Promise<void> {
  const { app, dialog, name } = deps
  if (process.platform !== 'darwin' || !app.isPackaged || app.isInApplicationsFolder()) return
  const declined = new JsonFile(join(deps.userData, 'mac-applications-guard.json'), {
    decode: raw => raw['declined'] === true,
    encode: value => ({ declined: value }),
  })
  if (declined.get()) return
  const { response } = await dialog.showMessageBox({
    type: 'question',
    message: `Move ${name} to the Applications folder?`,
    detail: DETAIL[bundleLocation(app.getPath('exe'), deps.home)](name),
    buttons: ['Move to Applications', 'Keep running here'],
    defaultId: 0,
    cancelId: 1,
  })
  if (response !== 0) {
    await declined.update(() => true)
    return
  }
  try {
    // A copy already there that is not running is replaced; a running one is left alone.
    app.moveToApplicationsFolder({ conflictHandler: kind => kind === 'exists' })
  } catch (error) {
    deps.log.warn('app', 'could not move to Applications', { error: String(error) })
  }
}
