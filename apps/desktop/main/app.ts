/**
 * The composition root: builds each module with its collaborators, wires Electron's app events
 * to the lifecycle, and opens the first window. Runs only in the primary instance.
 */

import { app, BrowserWindow, dialog, ipcMain, Menu, nativeTheme } from 'electron'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { BootFacts, Platform, ProfileId, WindowRole } from '@hermes/desktop-ipc'
import { DEFAULT_PROFILE, locateHermes } from './backend.ts'
import { Backends } from './backends.ts'
import { ChildRegistry, nodeSpawner } from './children.ts'
import { DeepLinks } from './deep-links.ts'
import { FileGrants } from './files.ts'
import { installGuard } from './guard.ts'
import { buildHandlers } from './handlers.ts'
import type { Identity } from './identity.ts'
import type { Launch } from './instance.ts'
import { registerHandlers } from './ipc.ts'
import { Lifecycle } from './lifecycle.ts'
import { FileLogger } from './log.ts'
import { menuTemplate } from './menu.ts'
import { quitPrompt } from './quit-prompt.ts'
import { Settings } from './settings.ts'
import { parseArgs } from './startup.ts'
import type { Startup } from './startup.ts'
import { Updater } from './updater.ts'
import { KeepAwakeBlocker } from './keep-awake.ts'
import { TrayMode } from './tray.ts'
import { toggleDevTools, Windows } from './windows.ts'
import type { RendererSource } from './windows.ts'

export interface Launches {
  /** Registers the handler for launches handed over by later starts (and macOS `open-url`). */
  onLaunch(listener: (launch: Launch) => void): void
  onOpenUrl(listener: (url: string) => void): void
}

export async function start(
  startup: Startup,
  identity: Identity,
  launches: Launches,
  appRoot: string,
): Promise<void> {
  const platform: Platform = startup.platform
  const logPath = join(startup.hermesHome, 'logs', 'desktop.log')
  const log = new FileLogger(logPath, { echo: !app.isPackaged })
  log.info('app', `starting ${identity.displayName} ${app.getVersion()}`, { pid: process.pid, platform })

  const children = new ChildRegistry(nodeSpawner)
  const settings = new Settings(app.getPath('userData'))
  const lifecycle = new Lifecycle({
    children,
    log,
    exit: () => app.exit(0),
    ask: work => void askToQuit(work),
  })

  const renderer: RendererSource =
    startup.devServer !== null
      ? { kind: 'url', url: startup.devServer }
      : { kind: 'file', path: join(appRoot, 'dist', 'renderer', 'index.html') }
  const facts = (role: WindowRole): BootFacts => ({
    window: role,
    platform,
    arch: process.arch,
    version: app.getVersion(),
    packaged: app.isPackaged,
    locale: app.getLocale(),
    dark: nativeTheme.shouldUseDarkColors,
    titleBar: platform === 'darwin' ? 'native' : 'custom',
    flags: { local: startup.args.local, freshInstall: startup.args.freshInstall },
  })
  const windows: Windows = new Windows({
    platform,
    renderer,
    preload: join(appRoot, 'dist', 'preload.cjs'),
    settings,
    log,
    facts,
    mainClose: () =>
      lifecycle.phase === 'quitting'
        ? 'close'
        : tray.hides
          ? 'hide'
          : platform === 'darwin'
            ? 'close'
            : 'quit',
    minimizeHides: () => tray.hides,
    requestQuit: () => lifecycle.requestQuit(),
    onWindowClosed: windowId => {
      lifecycle.forgetWindow(windowId)
      if (windows.main === null) deepLinks.reset()
    },
    onZoom: level => void settings.set({ zoomLevel: level }).then(applySettings),
  })
  const tray = new TrayMode({
    platform,
    iconPath: join(appRoot, 'assets', platform === 'darwin' ? 'icon-mac.png' : 'icon.png'),
    children,
    log,
    show: () => void windows.showMain(),
    quit: () => lifecycle.requestQuit(),
  })
  const keepAwake = new KeepAwakeBlocker()
  const deepLinks = new DeepLinks(link => {
    const main = windows.showMain()
    windows.pushTo(main.id, 'app.deepLink', link)
  })

  const primary: ProfileId = startup.args.profile ?? settings.activeProfile.get() ?? DEFAULT_PROFILE
  if (startup.args.profile !== null) void settings.activeProfile.update(() => startup.args.profile)
  const backends = new Backends(
    primary,
    {
      children,
      log,
      env: { ...process.env, HERMES_HOME: startup.hermesHome },
      remote:
        startup.remote === null
          ? null
          : {
              wsUrl: wsUrlOf(startup.remote.url),
              httpOrigin: new URL(startup.remote.url).origin,
              token: startup.remote.token ?? '',
            },
      locate: () =>
        locateHermes({
          override: startup.hermesCommand,
          hermesHome: startup.hermesHome,
          resourcesPath: app.isPackaged ? process.resourcesPath : null,
          home: homedir(),
          path: process.env['PATH'] ?? '',
          platform,
        }),
    },
    status => windows.broadcast('backend.changed', status),
  )
  const updater = new Updater(
    null,
    app.getVersion(),
    app.isPackaged ? 'This build does not update itself.' : 'Development build',
    status => windows.broadcast('updates.changed', status),
  )

  function applySettings(): void {
    const current = settings.get()
    windows.applyZoom(current.zoomLevel)
    keepAwake.apply(current.keepAwake, lifecycle.work.count > 0)
    void tray.apply(current.minimizeToTray)
    windows.broadcast('settings.changed', current)
  }

  async function askToQuit(work: { count: number; titles: readonly string[] }): Promise<void> {
    if (startup.skipQuitConfirm) return lifecycle.answer('quit')
    const prompt = quitPrompt(work)
    const parent = BrowserWindow.getFocusedWindow() ?? windows.main
    try {
      const options = {
        type: 'question' as const,
        message: prompt.message,
        detail: prompt.detail,
        buttons: [...prompt.buttons],
        cancelId: 0,
        defaultId: 0,
      }
      const { response } =
        parent === null ? await dialog.showMessageBox(options) : await dialog.showMessageBox(parent, options)
      lifecycle.answer(response === 1 ? 'quit' : 'keep')
    } catch {
      // A prompt that cannot be shown must not become a quit that cannot happen.
      lifecycle.answer('quit')
    }
  }

  lifecycle.onTeardown('windows', () => windows.destroyAll())
  lifecycle.onTeardown(
    'ipc',
    registerHandlers(
      ipcMain,
      buildHandlers({
        platform,
        logPath,
        log,
        lifecycle,
        windows,
        backends,
        deepLinks,
        files: new FileGrants(),
        settings,
        updater,
        relaunch: () => {
          app.relaunch()
          lifecycle.requestQuit(true)
        },
        settingsChanged: applySettings,
        workChanged: () => keepAwake.apply(settings.get().keepAwake, lifecycle.work.count > 0),
      }),
      event => windows.trust(event),
      log,
    ),
  )
  lifecycle.onTeardown('tray', () => tray.destroy())
  lifecycle.onTeardown('log', () => log.flush())

  app.on('before-quit', event => {
    if (lifecycle.phase === 'quit') return
    event.preventDefault()
    lifecycle.requestQuit()
  })
  app.on('window-all-closed', () => {
    if (platform !== 'darwin') lifecycle.requestQuit()
  })
  app.on('activate', () => {
    if (lifecycle.phase === 'running') windows.showMain()
  })
  launches.onOpenUrl(url => deepLinks.receive(url))
  launches.onLaunch(launch => {
    if (lifecycle.phase !== 'running') return
    const args = parseArgs(launch.argv)
    windows.showMain()
    if (args.deepLink !== null) deepLinks.receive(args.deepLink)
  })

  await app.whenReady()
  installGuard({
    isAppUrl: url => windows.isAppUrl(url),
    isOurs: contents => windows.ids().includes(BrowserWindow.fromWebContents(contents)?.id ?? -1),
  })
  if (app.isPackaged && !startup.skipProtocolRegistration) app.setAsDefaultProtocolClient('hermes')
  windows.showMain()
  applySettings()
  // The menu goes in after the first window: AppKit can crash on a key equivalent with no window.
  if (platform === 'darwin') {
    Menu.setApplicationMenu(
      Menu.buildFromTemplate(
        menuTemplate({
          appName: identity.displayName,
          about: () => app.showAboutPanel(),
          newWindow: () => windows.showMain(),
          command: command => {
            const target = BrowserWindow.getFocusedWindow() ?? windows.main
            if (target !== null) windows.pushTo(target.id, 'app.command', command)
          },
          toggleDevTools: () => {
            const target = BrowserWindow.getFocusedWindow()
            if (target !== null) toggleDevTools(target.webContents)
          },
          zoom: step =>
            void settings
              .set({ zoomLevel: step === 0 ? 0 : settings.get().zoomLevel + step * 0.1 })
              .then(applySettings),
        }),
      ),
    )
  }
  if (startup.args.deepLink !== null) deepLinks.receive(startup.args.deepLink)
  void backends.get(primary).connect()
}

function wsUrlOf(httpUrl: string): string {
  const url = new URL('/api/ws', httpUrl)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.href
}
