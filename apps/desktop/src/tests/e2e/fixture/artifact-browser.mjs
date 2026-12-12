// Exercise real IPC, the preview writer and native export. Replace only the
// OS handoffs, keeping the generated HTML in this test's private directory.
import { app, dialog, shell } from 'electron'
import { copyFile } from 'node:fs/promises'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const home = process.env['HERMES_HOME']
app.setPath('temp', home)
dialog.showSaveDialog = async (_window, options) => ({
  canceled: false,
  filePath: join(home, basename(options.defaultPath)),
})
shell.openExternal = async url => {
  const file = fileURLToPath(url)
  if (!file.startsWith(join(home, 'hermes-preview-'))) throw new Error('Unexpected preview URL')
  await copyFile(file, join(home, 'browser-preview.html'))
}
await import('../../../../dist/main.js')
