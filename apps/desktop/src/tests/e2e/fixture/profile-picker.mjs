// Answer the operating system's two modal file pickers. The production main process
// still owns the IPC handlers, sender checks and path resolution.
import { dialog } from 'electron'
import { join } from 'node:path'

const file = join(process.env['HERMES_DESKTOP_USER_DATA_DIR'], 'Shared profile.tar.gz')
dialog.showSaveDialog = async () => ({ canceled: false, filePath: file })
dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [file] })
await import('../../../../dist/main.js')
