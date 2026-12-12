/**
 * Main's handler for every invoke and send channel. Parameters arrive parsed and the caller
 * trusted (`ipc.ts`); each handler only does its one thing with the module that owns it.
 */

import {
  app,
  clipboard,
  ClipboardItem,
  dialog,
  nativeImage,
  nativeTheme,
  Notification,
  shell,
  systemPreferences,
} from 'electron'
import type { BrowserWindow, OpenDialogOptions } from 'electron'
import type { Caller, coreChannels, Handlers, HandlersOf, ProfileId } from '@hermes/desktop-ipc'
import type { Backends } from './backends.ts'
import type { DeepLinks } from './deep-links.ts'
import { join, resolve } from 'node:path'
import { pickedFiles, readFileContent, writeFileText } from './files.ts'
import type { Lifecycle } from './lifecycle.ts'
import type { Logger } from './log.ts'
import type { TerminalSession } from './session-terminal.ts'
import type { Settings } from './settings.ts'
import type { Updater } from './updates/updater.ts'
import { saveWebImage } from './web-image.ts'
import type { Windows } from './windows.ts'

export interface HandlerContext {
  readonly platform: NodeJS.Platform
  /** The user's home folder, for `~` in a path. */
  readonly home: string
  readonly logPath: string
  readonly log: Logger
  readonly lifecycle: Lifecycle
  readonly windows: Windows
  readonly backends: Backends
  readonly deepLinks: DeepLinks
  readonly settings: Settings
  readonly updater: Updater
  readonly resumeTerminal: (session: TerminalSession) => Promise<void>
  readonly relaunch: () => void
  readonly settingsChanged: () => void
  /** Lets a local dial held by an update go on (`updates/hold.ts`). */
  readonly startAnyway: () => boolean
  /** Persists the theme the renderer pinned (`native-theme.json`), for the next cold launch. */
  readonly pinTheme: (source: 'system' | 'light' | 'dark') => void
  readonly workChanged: () => void
}

const EXTERNAL = /^(https?|mailto):/i

/** Opens a web or mail link in the user's default app; anything else is refused (false). */
export async function openExternal(url: string): Promise<boolean> {
  if (!EXTERNAL.test(url)) return false
  await shell.openExternal(url)
  return true
}

/** The handlers each feature module builds for its own rows (`ipc/features/*.ts`). */
export type FeatureHandlers = Omit<Handlers, keyof HandlersOf<typeof coreChannels>>

export function buildHandlers(ctx: HandlerContext, features: FeatureHandlers): Handlers {
  return { ...coreHandlers(ctx), ...features }
}

function coreHandlers(ctx: HandlerContext): HandlersOf<typeof coreChannels> {
  const windowOf = (caller: Caller): BrowserWindow => {
    const window = ctx.windows.window(caller.windowId)
    if (window === null) throw new Error('That window is gone.')
    return window
  }
  const profileOf = (requested: ProfileId | undefined): ProfileId => requested ?? ctx.backends.primary
  const notifications = new Map<string, Notification>()

  return {
    'backend.status': () => ctx.backends.get(ctx.backends.primary).status,
    'backend.connect': ({ profile, retry }) => {
      const backend = ctx.backends.get(profileOf(profile))
      return retry ? backend.retry() : backend.connect()
    },
    'backend.startAnyway': () => ctx.startAnyway(),
    'backend.recycle': ({ profile }) => ctx.backends.get(profileOf(profile)).recycle(),
    'backend.retry': async () => {
      const backend = ctx.backends.get(ctx.backends.primary)
      await backend.retry()
      return backend.status
    },

    'app.activeWork': (work, caller) => {
      if ('unsavedFiles' in work) return ctx.windows.reportEdits(caller.windowId, work.unsavedFiles)
      ctx.lifecycle.reportWork(caller.windowId, work)
      ctx.workChanged()
    },
    'app.quit': () => ctx.lifecycle.requestQuit(),
    'app.relaunch': () => ctx.relaunch(),
    'app.deepLinkReady': (_params, caller) => {
      if (ctx.windows.main?.id === caller.windowId) ctx.deepLinks.ready()
    },

    'window.control': ({ action }, caller) => {
      const window = windowOf(caller)
      if (action === 'minimize') window.minimize()
      else if (action === 'maximize') window.maximize()
      else if (action === 'unmaximize') window.unmaximize()
      else if (action === 'close') window.close()
      else if (action === 'fullscreen') window.setFullScreen(!window.isFullScreen())
      else if (window.webContents.isDevToolsOpened()) window.webContents.closeDevTools()
      else window.webContents.openDevTools({ mode: 'detach' })
    },
    'window.openSession': ({ sessionId, profile }) => {
      ctx.windows.openSession(sessionId, profile ?? null)
    },
    'window.openInTerminal': session => {
      if (ctx.lifecycle.phase !== 'running') throw new Error('Hermes is shutting down.')
      return ctx.resumeTerminal(session)
    },
    'window.setAppearance': ({ theme, titleBarColor }, caller) => {
      nativeTheme.themeSource = theme
      ctx.pinTheme(theme)
      if (titleBarColor !== undefined) windowOf(caller).setBackgroundColor(titleBarColor)
    },
    'window.find': ({ text, forward, next }, caller) => {
      // Electron's `findNext` means "start a new search", the opposite of our `next`.
      windowOf(caller).webContents.findInPage(text, { forward, findNext: !next })
    },
    'window.stopFind': (_params, caller) => windowOf(caller).webContents.stopFindInPage('clearSelection'),

    'shell.openExternal': ({ url }) => openExternal(url),
    'image.save': ({ url }, caller) =>
      saveWebImage(url, async name => {
        let defaultPath = name
        try {
          defaultPath = join(app.getPath('downloads'), name)
        } catch {
          // Let the dialog use its last folder when the OS has no Downloads path.
        }
        const result = await dialog.showSaveDialog(windowOf(caller), { defaultPath })
        return result.canceled ? null : (result.filePath ?? null)
      }),
    'shell.reveal': ({ path }) => shell.showItemInFolder(path),
    'dialog.open': async ({ mode, multiple, title, filters }, caller) => {
      const properties: OpenDialogOptions['properties'] = [
        mode === 'directory' ? 'openDirectory' : 'openFile',
      ]
      if (multiple) properties.push('multiSelections')
      const result = await dialog.showOpenDialog(windowOf(caller), {
        properties,
        ...(title === undefined ? {} : { title }),
        ...(filters === undefined
          ? {}
          : { filters: filters.map(f => ({ name: f.name, extensions: [...f.extensions] })) }),
      })
      return result.canceled ? [] : pickedFiles(result.filePaths)
    },
    'dialog.save': async ({ defaultName, filters }, caller) => {
      const result = await dialog.showSaveDialog(windowOf(caller), {
        defaultPath: defaultName,
        ...(filters === undefined
          ? {}
          : { filters: filters.map(f => ({ name: f.name, extensions: [...f.extensions] })) }),
      })
      return result.canceled || result.filePath === undefined ? null : resolve(result.filePath)
    },
    'file.read': ({ path }) => readFileContent(path, ctx.home),
    'file.write': ({ path, text }) => writeFileText(path, text, ctx.home),
    'clipboard.writeText': ({ text }) => void clipboard.writeText(text),
    'clipboard.readText': () => clipboard.readText(),
    'clipboard.writeImage': async ({ dataUrl }) => {
      const image = nativeImage.createFromDataURL(dataUrl)
      if (image.isEmpty()) throw new Error('That image could not be read.')
      const png = new Blob([new Uint8Array(image.toPNG())], { type: 'image/png' })
      await clipboard.write([new ClipboardItem({ 'image/png': png })])
    },
    'notify.show': ({ id, title, body, sessionId, silent }) => {
      if (!Notification.isSupported()) return false
      const notification = new Notification({ title, body, silent: silent ?? false })
      notifications.set(id, notification)
      notification.on('click', () => {
        const main = ctx.windows.showMain()
        ctx.windows.pushTo(main.id, 'notify.clicked', { id, sessionId: sessionId ?? null })
      })
      notification.on('close', () => notifications.delete(id))
      notification.show()
      // Until the user looks: the taskbar entry flashes, the Dock icon bounces once.
      const main = ctx.windows.main
      if (main !== null && !main.isFocused()) {
        if (ctx.platform === 'darwin') app.dock?.bounce('informational')
        else main.flashFrame(true)
        main.once('focus', () => main.flashFrame(false))
      }
      return true
    },
    'permission.microphone': async () => {
      if (ctx.platform === 'darwin') return systemPreferences.askForMediaAccess('microphone')
      if (ctx.platform === 'win32') return systemPreferences.getMediaAccessStatus('microphone') === 'granted'
      return true
    },

    'settings.get': () => ctx.settings.get(),
    'settings.set': async change => {
      const next = await ctx.settings.set(change)
      ctx.settingsChanged()
      return next
    },

    'updates.status': () => ctx.updater.status,
    'updates.check': ({ force }) => ctx.updater.check(force),
    'updates.apply': () => (ctx.windows.protectEdits() ? ctx.updater.status : ctx.updater.apply()),

    'log.write': ({ level, message, source }) =>
      ctx.log[level]('renderer', message, source === undefined ? undefined : { source }),
    'log.reveal': () => shell.showItemInFolder(ctx.logPath),
  }
}
