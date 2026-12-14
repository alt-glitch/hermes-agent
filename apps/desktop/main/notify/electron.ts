/** The Electron side of notifications: the OS notification on macOS and Windows, and the windows. */

import { EventEmitter } from 'node:events'
import { app, Notification } from 'electron'
import type { BrowserWindow } from 'electron'
import { focusWindow } from '../windows.ts'
import type { Windows } from '../windows.ts'
import type { NotifyWindows, Toast, ToastOptions } from './notifier.ts'

/** Electron's notification (macOS, Windows) as a `Toast`. */
export function electronToast(options: ToastOptions): Toast {
  const toast = new EventEmitter<{ click: []; action: [index: number]; close: []; failed: [] }>()
  const notification = new Notification({
    title: options.title,
    body: options.body,
    silent: options.silent,
    actions: options.actions.map(text => ({ type: 'button' as const, text })),
  })
  notification.on('click', () => toast.emit('click'))
  notification.on('action', (details: unknown, legacyIndex: unknown) => {
    const index =
      typeof details === 'object' &&
      details !== null &&
      'actionIndex' in details &&
      Number.isInteger(details.actionIndex)
        ? Number(details.actionIndex)
        : Number.isInteger(legacyIndex)
          ? Number(legacyIndex)
          : -1
    if (index >= 0) toast.emit('action', index)
  })
  notification.on('close', () => toast.emit('close'))
  notification.on('failed', () => toast.emit('failed'))
  return Object.assign(toast, {
    show: () => {
      notification.show()
      return Promise.resolve(true)
    },
    close: () => notification.close(),
  })
}

/** The app's windows as a notification sees them. */
export function notifyWindows(windows: Windows, platform: NodeJS.Platform): NotifyWindows {
  const flashing = new WeakSet<BrowserWindow>()
  return {
    isOpen: windowId => windows.window(windowId) !== null,
    focus: windowId => {
      const window = windows.window(windowId)
      if (window !== null) focusWindow(window)
    },
    showMain: () => windows.showMain().id,
    attention: windowId => {
      const window = windows.window(windowId)
      if (window === null || window.isFocused() || flashing.has(window)) return
      if (platform === 'darwin') app.dock?.bounce('informational')
      else window.flashFrame(true)
      flashing.add(window)
      window.once('focus', () => {
        flashing.delete(window)
        if (!window.isDestroyed()) window.flashFrame(false)
      })
    },
    clicked: (windowId, click) => windows.pushTo(windowId, 'notify.clicked', click),
    action: (windowId, action) => windows.pushTo(windowId, 'notify.action', action),
  }
}
