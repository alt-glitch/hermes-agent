/**
 * The application menu. Only macOS has one; Windows and Linux ship without a menu bar and get
 * the same chords from `shortcuts.ts`. Items whose action lives in the renderer push an
 * `app.command` to the focused window.
 */

import type { MenuItemConstructorOptions } from 'electron'
import type { AppCommand } from '@hermes/desktop-ipc'

export interface MenuActions {
  readonly appName: string
  readonly about: () => void
  readonly newWindow: () => void
  readonly command: (command: AppCommand) => void
  readonly toggleDevTools: () => void
  readonly zoom: (step: -1 | 0 | 1) => void
}

/** Accelerators shown but not registered: `shortcuts.ts` already claims these chords. */
const shown = (accelerator: string) => ({ accelerator, registerAccelerator: false })

export function menuTemplate(actions: MenuActions): MenuItemConstructorOptions[] {
  const checkForUpdates: MenuItemConstructorOptions = {
    label: 'Check for Updates…',
    click: () => actions.command('open-updates'),
  }
  return [
    {
      label: actions.appName,
      submenu: [
        { label: `About ${actions.appName}`, click: actions.about },
        checkForUpdates,
        { type: 'separator' },
        { role: 'services' },
        { type: 'separator' },
        { role: 'hide' },
        { role: 'hideOthers' },
        { role: 'unhide' },
        { type: 'separator' },
        { role: 'quit' },
      ],
    },
    {
      label: 'File',
      submenu: [
        { label: 'New Window', click: actions.newWindow },
        { label: 'Open Folder…', click: () => actions.command('open-folder') },
        { type: 'separator' },
        { label: 'Close', ...shown('Cmd+W'), click: () => actions.command('close-tab') },
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'pasteAndMatchStyle' },
        { role: 'delete' },
        { role: 'selectAll' },
        { type: 'separator' },
        {
          label: 'Substitutions',
          submenu: [{ role: 'showSubstitutions' }, { type: 'separator' }, { role: 'toggleTextReplacement' }],
        },
      ],
    },
    {
      label: 'View',
      submenu: [
        { label: 'Reload', ...shown('Cmd+R'), click: () => actions.command('reload') },
        { role: 'forceReload' },
        { label: 'Toggle Developer Tools', ...shown('Alt+Cmd+I'), click: actions.toggleDevTools },
        { type: 'separator' },
        { label: 'Actual Size', ...shown('Cmd+0'), click: () => actions.zoom(0) },
        { label: 'Zoom In', ...shown('Cmd+Plus'), click: () => actions.zoom(1) },
        { label: 'Zoom Out', ...shown('Cmd+-'), click: () => actions.zoom(-1) },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: 'Window',
      role: 'windowMenu',
      submenu: [{ role: 'minimize' }, { role: 'zoom' }, { role: 'front' }],
    },
    { label: 'Help', role: 'help', submenu: [checkForUpdates] },
  ]
}
