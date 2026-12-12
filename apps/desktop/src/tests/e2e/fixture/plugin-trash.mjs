// Keep both OS interactions inside the disposable app home. The native
// handler still chooses the path, checks ownership and revokes consent.
import { dialog, shell } from 'electron'
import { rename } from 'node:fs/promises'
import { join } from 'node:path'

const home = process.env['HERMES_HOME']
const folder = join(home, 'desktop-plugins', 'trail')
dialog.showMessageBox = async (_window, options) => {
  if (!options?.detail?.startsWith(folder + '\n') || options?.buttons?.[1] !== 'Move to Trash')
    throw new Error('Unexpected confirmation')
  return { response: 1, checkboxChecked: false }
}
shell.trashItem = async path => {
  if (path !== folder) throw new Error('Unexpected trash target')
  await rename(path, join(home, 'Trash'))
}
await import('../../../../dist/main.js')
