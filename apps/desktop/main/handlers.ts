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
import type { Caller, coreChannels, Handlers, HandlersOf, ParamsOf, ProfileId } from '@hermes/desktop-ipc'
import { groupJournal } from './group-journal.ts'
import type { Backends } from './backends.ts'
import type { DeepLinks } from './deep-links.ts'
import { join, resolve } from 'node:path'
import { pickedFiles, readFileContent } from './files.ts'
import type { Lifecycle } from './lifecycle.ts'
import type { Logger } from './log.ts'
import type { TerminalSession } from './session-terminal.ts'
import type { Settings } from './settings.ts'
import type { Updater } from './updates/updater.ts'
import { Downloads } from './downloads.ts'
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
  readonly downloadSignal: (request: ParamsOf<'file.save'>) => AbortSignal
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
  return { ...coreHandlers(ctx, features['fs.writeText']), ...features }
}

function coreHandlers(
  ctx: HandlerContext,
  saveText: FeatureHandlers['fs.writeText'],
): HandlersOf<typeof coreChannels> {
  const windowOf = (caller: Caller): BrowserWindow => {
    const window = ctx.windows.window(caller.windowId)
    if (window === null) throw new Error('That window is gone.')
    return window
  }
  // A gateway can switch between creating a pop-out and its first backend request.
  const checkWindow = (caller: Caller): void => {
    const role = ctx.windows.roleOf(caller.windowId)
    if (role?.kind === 'session') ctx.backends.windowTarget(role.target)
  }
  const profileOf = (requested: ProfileId | undefined): ProfileId => requested ?? ctx.backends.primary
  const notifications = new Map<string, Notification>()
  const downloads = new Downloads()
  const choose = async (caller: Caller, name: string) => {
    let defaultPath = name
    try {
      defaultPath = join(app.getPath('downloads'), name)
    } catch {
      // Let the dialog use its last folder when the OS has no Downloads path.
    }
    const result = await dialog.showSaveDialog(windowOf(caller), { defaultPath })
    return result.canceled ? null : (result.filePath ?? null)
  }

  return {
    'backend.status': () => ctx.backends.get(ctx.backends.primary).status,
    'backend.connect': ({ profile, retry }, caller) => {
      checkWindow(caller)
      const backend = ctx.backends.get(profileOf(profile))
      return retry ? backend.retry() : backend.connect()
    },
    'backend.startAnyway': () => ctx.startAnyway(),
    'backend.recycle': ({ profile }, caller) => {
      checkWindow(caller)
      return ctx.backends.get(profileOf(profile)).recycle()
    },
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
    'window.openSession': ({ sessionId, profile, target }, caller) => {
      checkWindow(caller)
      ctx.windows.openSession(sessionId, profileOf(profile), ctx.backends.windowTarget(target))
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
    'image.save': ({ url }, caller) => saveWebImage(url, name => choose(caller, name)),
    'file.part': (part, caller) => downloads.receive(caller.windowId, part),
    'file.save': async (item, caller) => {
      const owner = caller.windowId
      const contents = windowOf(caller).webContents
      const gateway = ctx.downloadSignal(item)
      const page = new AbortController()
      const stop = () => page.abort()
      const navigate = (event: { isMainFrame: boolean; isSameDocument: boolean }) => {
        if (event.isMainFrame && !event.isSameDocument) stop()
      }
      contents.once('render-process-gone', stop)
      contents.once('destroyed', stop)
      contents.on('did-start-navigation', navigate)
      try {
        return await downloads.save(owner, item, {
          home: ctx.home,
          signal: AbortSignal.any([gateway, page.signal]),
          choose: name => choose(caller, name),
          request: message => ctx.windows.pushTo(owner, 'file.next', message),
        })
      } finally {
        contents.off('render-process-gone', stop)
        contents.off('destroyed', stop)
        contents.off('did-start-navigation', navigate)
      }
    },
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
    // Exports and editor saves share staging and the same hard-link reservations.
    'file.write': async (params, caller) => {
      const result = await saveText(params, caller)
      if (!result.ok) throw new Error(result.error.message)
    },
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

    'group.pending': (input, caller) => {
      const origin = new URL(windowOf(caller).webContents.getURL()).origin
      return groupJournal(app.getPath('userData'), origin, input, () => {
        if (ctx.windows.roleOf(caller.windowId)?.kind !== 'main' || input.profile !== ctx.backends.primary)
          throw new Error('Group recovery belongs to the active profile window.')
        ctx.backends.windowTarget(input.target)
        return ctx.backends.groupEndpoint()
      })
    },
    'profile.readDefault': target => ctx.settings.activeProfile.read(ctx.backends.windowTarget(target)),
    'profile.changeDefault': async ({ target, change }) => {
      await ctx.settings.activeProfile.change(() => ctx.backends.windowTarget(target).gateway, change)
      const view = ctx.settings.activeProfile.read(ctx.backends.windowTarget(target))
      ctx.windows.broadcast('profile.defaultChanged', view)
      return view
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
