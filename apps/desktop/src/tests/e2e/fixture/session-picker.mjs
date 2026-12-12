// Answer only the OS picker. Exercise the real owner-scoped export, default name, and file write.
import { dialog } from 'electron'
import { basename, join } from 'node:path'

if (process.env['HERMES_TEST_PROJECT_FOLDER']) {
  dialog.showOpenDialog = async () => ({
    canceled: false,
    filePaths: [process.env['HERMES_TEST_PROJECT_FOLDER']],
  })
}

dialog.showSaveDialog = async (_window, options) => ({
  canceled: false,
  filePath: join(process.env['HERMES_DESKTOP_USER_DATA_DIR'], basename(options.defaultPath)),
})
await import('../../../../dist/main.js')
