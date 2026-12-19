/**
 * The composition root: builds each module with its collaborators, wires Electron's app events
 * to the lifecycle, and opens the first window. Runs only in the primary instance.
 */

import {
  app,
  BrowserWindow,
  dialog,
  globalShortcut,
  ipcMain,
  Menu,
  nativeTheme,
  powerMonitor,
  protocol,
  session,
  shell,
  Notification,
} from 'electron'
import { existsSync } from 'node:fs'
import { mkdir } from 'node:fs/promises'
import { homedir, release } from 'node:os'
import { join } from 'node:path'
import type { BootFacts, Platform, WindowRole } from '@hermes/desktop-ipc'
import { pluginReviewKey } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { ownAppImage, relaunchTarget } from './appimage.ts'
import { ChildRegistry, nodeSpawner } from './children.ts'
import { SSH_DEFAULTS } from './connections/ssh.ts'
import { wireConnections } from './connections/wire.ts'
import { DeepLinks } from './deep-links.ts'
import { desktopPluginHandlers } from './desktop-plugins.ts'
import { liftProfileDesktopPlugins } from './desktop-plugins-lift.ts'
import { installGuard } from './guard.ts'
import { browserFeatures } from './browser.ts'
import { resumeInTerminal } from './session-terminal.ts'
import { ThemeMarketplace } from './themes/marketplace.ts'
import { buildHandlers } from './handlers.ts'
import type { DesktopConfig } from './desktop-config.ts'
import type { Identity } from './identity.ts'
import type { LaunchRemedy, Outcome, Plan } from './launch-remedy.ts'
import { remoteDisplayReason, SWITCH, writeRecord } from './launch-remedy.ts'
import { GatewayService } from './gateway-service.ts'
import { findInstaller, pinOf, RuntimeInstaller, runtimeHandlers } from './install.ts'
import type { Launch } from './instance.ts'
import { installDirOf, locateHermes } from './locate.ts'
import { registerHandlers } from './ipc.ts'
import { Lifecycle } from './lifecycle.ts'
import { FileLogger } from './log.ts'
import { Editing } from './edit.ts'
import { MEDIA_SCHEME, mediaHandler } from './media.ts'
import { linkCli } from './cli-link.ts'
import { offerApplicationsFolder } from './mac-install.ts'
import { menuTarget, menuTemplate } from './menu.ts'
import { Power, powerHandlers } from './power.ts'
import { uninstaller } from './uninstall-host.ts'
import { outsideOpener } from './external-open-host.ts'
import { StreamThrottle } from './stream-throttle.ts'
import { linuxWayland } from './windows/hud.ts'
import { Telemetry, telemetryHandlers } from './telemetry.ts'
import { installDownloads, loginShellPath, mergePath } from './os-integration.ts'
import { Preferences, preferencesHandlers } from './preferences.ts'
import { quitPrompt } from './quit-prompt.ts'
import { Settings } from './settings.ts'
import { parseArgs } from './startup.ts'
import type { Startup } from './startup.ts'
import { mechanismFor } from './updates/mechanism.ts'
import { updatePlan } from './updates/plan.ts'
import { Updater } from './updates/updater.ts'
import { KeepAwakeBlocker } from './keep-awake.ts'
import { SleepOffer } from './sleep-offer.ts'
import { TrayMode } from './tray.ts'
import { electronToast, notifyWindows } from './notify/electron.ts'
import { Notifier } from './notify/notifier.ts'
import { McpOAuthCallbacks } from './mcp-oauth.ts'
import { UserDevices } from './user-device/index.ts'
import { AmbientClaims } from './notify/ambient.ts'
import { linuxNotifier } from './notify/linux.ts'
import { toggleDevTools, Windows } from './windows.ts'
import type { RendererSource } from './windows.ts'
import { windowFeatures } from './windows/features.ts'
import { workspaceFeatures } from './workspace/index.ts'
import { PdfPreviews } from './workspace/pdf.ts'
import { supportOf, WindowLook } from './translucency.ts'
import { systemProbe, UpdateGate } from './updates/hold.ts'
import { reportHandoff } from './updates/report.ts'
import { readJson } from './json-file.ts'

export interface Launches {
  /** Registers the handler for launches handed over by later starts (and macOS `open-url`). */
  onLaunch(listener: (launch: Launch) => void): void
  onOpenUrl(listener: (url: string) => void): void
}

/** What entry decided before `ready`: the config.yaml keys and the launch remedies. */
export interface LaunchContext {
  readonly config: DesktopConfig
  readonly plan: Plan
  readonly remedy: LaunchRemedy
  readonly remedyPath: string
}

export async function start(
  startup: Startup,
  shipped: Identity,
  launches: Launches,
  appRoot: string,
  context: LaunchContext,
): Promise<void> {
  const platform: Platform = startup.platform
  const logPath = join(startup.hermesHome, 'logs', 'desktop.log')
  const log = new FileLogger(logPath, { echo: !app.isPackaged })
  const { config } = context
  const identity = { ...shipped, feedBase: config.updateFeedBase ?? shipped.feedBase }
  log.info('app', `starting ${identity.displayName} ${app.getVersion()}`, { pid: process.pid, platform })
  if (config.ignored.length > 0) log.warn('config', 'config.yaml keys ignored', { keys: config.ignored })
  if (context.plan.switches.length > 0) {
    log.warn('launch', 'starting with remedies', {
      switches: context.plan.switches.map(item => item.name),
      reason: context.plan.reason,
    })
  }

  let exitAction = exitNow
  const children = new ChildRegistry(nodeSpawner)
  const settings = new Settings(app.getPath('userData'))
  const lifecycle = new Lifecycle({
    children,
    protectEdits: () => windows.protectEdits(),
    log,
    // An update that installs on the way out replaces this once every child is stopped.
    exit: () => exitAction(),
    ask: work => void askToQuit(work),
  })

  const renderer: RendererSource =
    startup.devServer !== null
      ? { kind: 'url', url: startup.devServer }
      : { kind: 'file', path: join(appRoot, 'dist', 'renderer', 'index.html') }
  const look: WindowLook = new WindowLook({
    userData: app.getPath('userData'),
    platform,
    support: supportOf(platform, release()),
    dark: () => nativeTheme.shouldUseDarkColors,
    appWindows: () => windows.appWindows(),
  })
  // The theme the user pinned, before the first window takes its backing from it.
  nativeTheme.themeSource = look.themeSource
  const desktopPlugins = join(startup.hermesHome, 'desktop-plugins')
  // Plugins older builds kept per profile move to the app's own folder before any page scans it.
  await mkdir(desktopPlugins, { recursive: true }).catch(() => undefined)
  const lifted = await liftProfileDesktopPlugins(startup.hermesHome, desktopPlugins)
  if (lifted.length > 0)
    log.info('plugins', 'moved per-profile desktop plugins to the app', { folders: lifted })
  // main's REMOTE_DISPLAY_REASON: the override first, both ways.
  const remoteDisplay =
    startup.gpu === 'on'
      ? null
      : startup.gpu === 'off'
        ? 'override (HERMES_DESKTOP_DISABLE_GPU)'
        : remoteDisplayReason(platform, process.env)
  const facts = (role: WindowRole): BootFacts => ({
    window: role,
    platform,
    arch: process.arch,
    version: app.getVersion(),
    packaged: app.isPackaged,
    desktopPlugins,
    locale: app.getLocale(),
    dark: nativeTheme.shouldUseDarkColors,
    titleBar: platform === 'darwin' ? 'native' : 'custom',
    flags: { local: startup.args.local, freshInstall: startup.args.freshInstall },
    translucency: { ...look.support, state: look.translucency },
    remoteDisplay,
  })
  const telemetry = new Telemetry(app.getPath('userData'))
  const openOutside = outsideOpener({ platform, wsl: startup.wsl, home: homedir(), log })
  const streamThrottle = new StreamThrottle({
    keepFullscreenPainting: linuxWayland(platform, process.env, process.argv),
  })
  const windows: Windows = new Windows({
    platform,
    renderer,
    preload: join(appRoot, 'dist', 'preload.cjs'),
    settings,
    log,
    facts,
    look,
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
      workspace.forgetWindow(windowId)
      if (windows.main === null) deepLinks.reset()
    },
    onZoom: level => void settings.set({ zoomLevel: level }).then(applySettings),
    onRendererGone: (windowId, reason) => {
      telemetry.rendererGone(windowId, reason)
      // A dead page's last report would keep the dial and keep-awake on until quit; a reload reports again.
      lifecycle.forgetWindow(windowId)
      workChanged()
    },
    onAppWindow: window => streamThrottle.register(window),
  })
  const features = windowFeatures({
    windows,
    settings,
    log,
    platform,
    globalShortcut,
    translucency: () => look.translucency,
  })
  const browser = browserFeatures({
    windows,
    log,
    guestPreload: join(appRoot, 'dist', 'guest.cjs'),
    reach: (profile, url) => connections.reach(profile, url),
    openOutside,
  })
  const tray = new TrayMode({
    platform,
    iconPath: join(appRoot, 'assets', platform === 'darwin' ? 'icon-mac.png' : 'icon.png'),
    children,
    log,
    show: () => void windows.showMain(),
    reveal: () => {
      const main = windows.main
      if (main !== null && !main.isDestroyed() && !main.isVisible()) windows.showMain()
    },
    quit: () => lifecycle.requestQuit(),
    changed: status => windows.broadcast('tray.changed', status),
  })
  const linuxToasts =
    platform === 'linux'
      ? linuxNotifier({
          busAddress: startup.notifications.bus,
          noActions: !startup.notifications.buttons,
        })
      : null
  const mcpOAuth = new McpOAuthCallbacks()
  const notifier = new Notifier({
    windows: notifyWindows(windows, platform),
    create: linuxToasts === null ? electronToast : options => linuxToasts.create(options),
    supported: () =>
      linuxToasts === null ? Promise.resolve(Notification.isSupported()) : linuxToasts.available(),
    releaseOnClose: linuxToasts !== null,
  })
  const keepAwake = new KeepAwakeBlocker()
  const ambient = new AmbientClaims()
  const deepLinks = new DeepLinks(
    link => {
      const main = windows.showMain()
      windows.pushTo(main.id, 'app.deepLink', link)
    },
    () => windows.activateMain(),
    () => {
      const main = windows.showMain()
      windows.pushTo(main.id, 'app.command', 'open-updates')
    },
  )

  const preferences = new Preferences(startup.hermesHome)
  const marketplace = new ThemeMarketplace()
  await preferences.migrateShell().catch(() => {
    // A locked or read-only home still opens in Portal. Retry on the next launch.
    log.warn('preferences', 'Could not update the saved desktop layout.')
  })
  let power: Power | null = null
  // One environment for every Hermes child; its PATH gains the login shell's once that answers.
  const childEnv: NodeJS.ProcessEnv = { ...process.env, HERMES_HOME: startup.hermesHome }
  const userDevices = await UserDevices.open({
    userData: app.getPath('userData'),
    hermesHome: startup.hermesHome,
    appVersion: app.getVersion(),
    platform,
    env: childEnv,
    broadcast: state => windows.broadcast('userDevice.changed', state),
    log,
  })
  const widenPath = async (): Promise<void> => {
    const path = await loginShellPath(children, process.env['SHELL'])
    if (path !== null) childEnv['PATH'] = mergePath(path, childEnv['PATH'] ?? '', ':')
  }
  const shellPath = app.isPackaged && platform !== 'win32' ? widenPath() : Promise.resolve()
  const editing = new Editing({
    contentsOf: caller => windows.window(caller.windowId)?.webContents ?? null,
    isOurs: contents => windows.ids().includes(BrowserWindow.fromWebContents(contents)?.id ?? -1),
  })
  const pdfs = new PdfPreviews()
  const workspace = workspaceFeatures({
    pdfs,
    children,
    log,
    env: childEnv,
    home: homedir(),
    dataUrlMaxMb: () => settings.get().dataUrlReadMaxMb,
    projectDir: () => settings.get().projectDir,
    terminal: (owner, cwd) => connections.terminal(owner, cwd),
    localChatWindows: () => {
      if (connections.target().kind !== 'local') return null
      return windows.ids().filter(id => {
        const kind = windows.roleOf(id)?.kind
        return kind === 'main' || kind === 'instance' || kind === 'session' || kind === 'hud'
      })
    },
    platform,
    appRoot,
    version: app.getVersion(),
    pushTo: (windowId, channel, payload) => windows.pushTo(windowId, channel, payload),
  })
  const resourcesPath = app.isPackaged ? process.resourcesPath : null
  // A tree run (not packaged) runs the tree's own Hermes when it has one: apps/desktop -> repository.
  const sourceRoot = app.isPackaged ? null : join(appRoot, '..', '..')
  const stamp = resourcesPath === null ? null : readStamp(join(resourcesPath, 'install-stamp.json'))
  const primary = await settings.activeProfile.launch(
    startup.hermesHome,
    startup.args.profile,
    startup.remote !== null,
    () => log.warn('preferences', 'Could not update the remembered Desktop profile.'),
  )
  const locate = (): ReturnType<typeof locateHermes> =>
    locateHermes({
      platform,
      resourcesPath,
      override: startup.hermesCommand,
      overrideRoot: startup.hermesRoot,
      sourceRoot,
      hermesHome: startup.hermesHome,
      home: homedir(),
      ignoreExisting: startup.ignoreExisting,
    })
  const updateGate = new UpdateGate(startup.hermesHome, systemProbe(platform), message =>
    log.warn('updates', message),
  )
  const { backends, connections, oauthWindows } = wireConnections({
    startup,
    mainWindow: () => windows.main?.id ?? null,
    gate: updateGate,
    userData: app.getPath('userData'),
    children,
    log,
    env: childEnv,
    primary,
    locate,
    ssh: {
      command: config.sshPath ?? SSH_DEFAULTS.command,
      connectTimeoutS: config.sshConnectTimeoutS ?? SSH_DEFAULTS.connectTimeoutS,
      forwardTimeoutS: config.sshForwardTimeoutS ?? SSH_DEFAULTS.forwardTimeoutS,
    },
    onStatus: status => windows.broadcast('backend.changed', status),
    onExit: profile => windows.broadcast('backend.exited', { profile, code: null, signal: null }),
    // A removed connection's remembered profile, and its agents' "Execution on this computer" settings and grants.
    forgetProfile: async id => {
      await Promise.all([settings.activeProfile.forgetGateway(id), userDevices.forgetConnection(id)])
    },
    onConnections: view => {
      pdfs.generation(view.generation)
      windows.broadcast('connections.changed', view)
    },
    protectEdits: () => windows.protectEdits(),
  })
  const gatewayService = new GatewayService({
    children,
    log,
    locate,
    env: childEnv,
    targetKind: () => connections.target().kind,
    broadcast: status => windows.broadcast('gatewayService.changed', status),
  })
  const installer = new RuntimeInstaller({
    children,
    log,
    installer: () =>
      findInstaller({
        platform,
        override: startup.installer,
        resourcesPath,
        sourceRoot,
        exists: existsSync,
      }),
    installDir: installDirOf(startup.hermesHome, platform),
    hermesHome: startup.hermesHome,
    pin: pinOf(stamp),
    env: childEnv,
    onStatus: status => windows.broadcast('runtime.changed', status),
    onLine: line => windows.broadcast('runtime.line', line),
  })
  const plan = updatePlan({
    packaged: app.isPackaged,
    platform,
    identity,
    stamp,
    appImage: ownAppImage(process.execPath, process.env),
    feedOverride: startup.updateFeed,
  })
  const updater = new Updater(
    plan.kind === 'none' ? plan.reason : 'Checking how this build updates…',
    () => settings.get().backgroundPrestage,
    status => windows.broadcast('updates.changed', status),
  )
  async function attachUpdates(): Promise<void> {
    const mechanism = await mechanismFor(plan, {
      identity,
      children,
      log,
      hermes: () => locate()?.command ?? null,
      emit: status => updater.report(status),
      hermesHome: startup.hermesHome,
      userData: app.getPath('userData'),
      quit: exit => {
        if (windows.protectEdits()) return
        if (exit !== undefined) exitAction = exit
        lifecycle.requestQuit(true)
      },
    })
    if (mechanism === null) return
    updater.attach(mechanism, app.getVersion())
    setTimeout(() => void updater.check(false), 10_000).unref()
  }

  /** A window's turns changed: keep-awake while working and the chat windows' throttling ride them. */
  function workChanged(): void {
    const working = lifecycle.work.count > 0
    keepAwake.apply(settings.get().keepAwake, working)
    streamThrottle.update(working)
  }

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
  lifecycle.onTeardown('marketplace', () => marketplace.close())
  lifecycle.onTeardown('look', () => look.flush())
  lifecycle.onTeardown('backends', () => backends.stop())
  lifecycle.onTeardown(
    'ipc',
    registerHandlers(
      ipcMain,
      buildHandlers(
        {
          platform,
          wsl: startup.wsl,
          home: homedir(),
          hermesHome: startup.hermesHome,
          logPath,
          recentLog: () => log.recent(),
          log,
          lifecycle,
          windows,
          backends,
          deepLinks,
          settings,
          updater,
          downloadSignal: request =>
            connections.downloadSignal(request.gateway, request.generation, request.path !== null),
          resumeTerminal: request => {
            if (connections.target().kind !== 'local')
              throw new Error('Open in terminal requires a local chat.')
            return resumeInTerminal(
              {
                command: locate()?.command ?? null,
                platform,
                env: childEnv,
                home: homedir(),
                hermesHome: startup.hermesHome,
                userData: app.getPath('userData'),
              },
              request,
            )
          },
          relaunch: () => {
            if (windows.protectEdits()) return
            app.relaunch()
            lifecycle.requestQuit(true)
          },
          settingsChanged: applySettings,
          startAnyway: pid => updateGate.startAnyway(pid),
          pinTheme: source => void look.pinTheme(source),
          workChanged,
          openOutside,
          voiceActive: (windowId, active) => {
            const window = windows.window(windowId)
            if (window !== null) streamThrottle.setVoiceActive(window, active)
          },
        },
        {
          ...runtimeHandlers(
            installer,
            () => void backends.get(backends.primary).retry(),
            () => locate()?.source === 'bundle',
            log,
          ),
          ...preferencesHandlers(preferences, snapshot => windows.broadcast('prefs.changed', snapshot)),
          ...desktopPluginHandlers({
            root: desktopPlugins,
            confirm: async (windowId, id, folder) => {
              const parent = windows.window(windowId)
              if (!parent) return false
              const result = await dialog.showMessageBox(parent, {
                type: 'warning',
                message: 'Move ' + id + ' to the trash?',
                detail:
                  folder +
                  '\n\nThis removes the local desktop plugin for all profiles. Saved settings are kept.',
                buttons: ['Cancel', 'Move to Trash'],
                defaultId: 0,
                cancelId: 0,
              })
              return result.response === 1 && !parent.isDestroyed()
            },
            trash: path => shell.trashItem(path),
            forget: async id => {
              const written = await preferences.write([{ key: pluginReviewKey(id), value: null }])
              windows.broadcast('prefs.changed', written.snapshot)
            },
          }),
          ...editing.handlers(),
          ...powerHandlers(
            () => power,
            () => void settings.markKeepAwakeOffered(),
          ),
          ...telemetryHandlers(telemetry),
          ...features.handlers,
          ...connections.handlers(),
          ...workspace.handlers,
          ...gatewayService.handlers(),
          ...browser.handlers,
          ...notifier.handlers(),
          ...mcpOAuth.handlers(),
          ...userDevices.handlers(),
          ...uninstaller({
            platform,
            stamp,
            hermesHome: startup.hermesHome,
            children,
            env: childEnv,
            locate,
            protectEdits: () => windows.protectEdits(),
            quit: () => lifecycle.requestQuit(true),
            log,
          }).handlers(),
          ...tray.handlers(async enabled => {
            await settings.set({ minimizeToTray: enabled })
            applySettings()
          }),
          'ambient.claim': ({ key }) => ambient.claim(key),
          'appearance.searchThemes': ({ query }, caller) => marketplace.search(query, caller.windowId),
          'appearance.fetchTheme': ({ id }) => marketplace.fetchTheme(id),
          'appearance.translucency': state => look.set(state),
        },
      ),
      event => windows.trust(event),
      log,
    ),
  )
  lifecycle.onTeardown(
    'preferences',
    preferences.watch(snapshot => windows.broadcast('prefs.changed', snapshot)),
  )
  const remedied = (outcome: Outcome): void => {
    writeRecord(context.remedyPath, outcome.record)
    if (outcome.relaunch === null || lifecycle.phase !== 'running' || windows.protectEdits()) return
    log.warn('launch', `relaunching with --${SWITCH[outcome.relaunch.remedy].name}`, {
      reason: outcome.relaunch.reason,
    })
    const sandbox = outcome.relaunch.remedy === 'no-sandbox' && platform === 'linux' ? ['--no-sandbox'] : []
    app.relaunch({
      args: [...process.argv.slice(1), ...sandbox],
      execPath: relaunchTarget(process.execPath, process.env),
    })
    lifecycle.requestQuit(true)
  }
  const startedAt = performance.now()
  app.on('child-process-gone', (_event, details) => {
    if (details.reason === 'clean-exit') return
    log.warn('launch', `${details.type} process gone`, { reason: details.reason, exitCode: details.exitCode })
    if (details.type === 'GPU')
      remedied(context.remedy.on({ kind: 'gpu-gone', atMs: performance.now() - startedAt }))
    else if (details.reason === 'launch-failed') remedied(context.remedy.on({ kind: 'launch-failed' }))
  })
  app.on('browser-window-created', (_event, window) =>
    window.once('show', () =>
      remedied(context.remedy.on({ kind: 'revealed', atMs: performance.now() - startedAt })),
    ),
  )
  lifecycle.onTeardown('launch', () =>
    writeRecord(context.remedyPath, context.remedy.on({ kind: 'quit' }).record),
  )
  lifecycle.onTeardown('workspace', () => workspace.close())
  lifecycle.onTeardown('shortcuts', () => features.chords.releaseAll())
  lifecycle.onTeardown('tray', () => tray.destroy())
  lifecycle.onTeardown('notifications', () => linuxToasts?.dispose())
  lifecycle.onTeardown('mcp-oauth', () => mcpOAuth.close())
  lifecycle.onTeardown('user-device', () => userDevices.close())
  lifecycle.onTeardown('updates', () => updater.stop())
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
  editing.seedLanguages()
  // powerMonitor exists only once the app is ready; handlers registered earlier read it lazily.
  const sleepOffer = new SleepOffer({
    offered: () => settings.keepAwakeOffered,
    offer: () => {
      const main = windows.main
      if (main === null || main.isDestroyed()) return false
      windows.pushTo(main.id, 'power.keepAwakeOffer', null)
      return true
    },
  })
  powerMonitor.on('suspend', () =>
    sleepOffer.suspended(
      settings.get().keepAwake,
      lifecycle.work.count > 0,
      powerMonitor.getSystemIdleTime(),
    ),
  )
  power = new Power(
    powerMonitor,
    platform,
    state => windows.broadcast('power.changed', state),
    () => {
      windows.broadcast('power.resumed', { at: Date.now() })
      sleepOffer.resumed()
      // A wake can leave the backend gone (a laptop's gateway killed, a tunnel dropped): check now.
      void backends.get(backends.primary).connect()
    },
  )
  lifecycle.onTeardown('power', () => power?.stop())
  installDownloads(session.defaultSession, app.getPath('downloads'))
  const media = mediaHandler(() => connections.mediaSource())
  protocol.handle(MEDIA_SCHEME, request => pdfs.serve(request) ?? media(request))
  // A launch after an update the app handed to `hermes update`: say how it ended.
  void reportHandoff({
    userData: app.getPath('userData'),
    home: startup.hermesHome,
    log,
    now: () => Date.now(),
    ask: async options => (await dialog.showMessageBox(options)).response,
    openUpdates: () => deepLinks.openUpdates(),
    reveal: path => shell.showItemInFolder(path),
  }).catch(error => log.warn('updates', 'could not report the last update', { error: String(error) }))
  void offerApplicationsFolder({
    app,
    dialog,
    userData: app.getPath('userData'),
    home: homedir(),
    name: identity.displayName,
    log,
  })
  // A bundled build makes `hermes` work in a terminal too (not from an AppImage: its mount goes away).
  const bundled = resourcesPath === null ? null : join(resourcesPath, 'agent-payload', 'bin', 'hermes')
  if (
    bundled !== null &&
    platform !== 'win32' &&
    ownAppImage(process.execPath, process.env) === null &&
    existsSync(bundled)
  ) {
    void linkCli(join(homedir(), '.local', 'bin'), bundled, target => target.includes('/agent-payload/bin/'))
      .then(outcome => log.info('app', `hermes command link: ${outcome}`))
      .catch((error: unknown) => log.warn('app', 'hermes command not linked', { error: String(error) }))
  }
  if ((startup.rendererAccessibility ?? config.rendererAccessibility) === true) {
    app.setAccessibilitySupportEnabled(true)
  }
  await connections.load()
  lifecycle.onTeardown('connections', connections.watch())
  installGuard({
    pdfs,
    isAppUrl: url => windows.isAppUrl(url),
    mayBrowse: contents => oauthWindows.owns(contents),
    openOutside,
    isOurs: contents => windows.ids().includes(BrowserWindow.fromWebContents(contents)?.id ?? -1),
  })
  if (app.isPackaged && !startup.skipProtocolRegistration) app.setAsDefaultProtocolClient('hermes')
  windows.showMain()
  features.quickEntry.start()
  applySettings()
  // The menu goes in after the first window: AppKit can crash on a key equivalent with no window.
  if (platform === 'darwin') {
    Menu.setApplicationMenu(
      Menu.buildFromTemplate(
        menuTemplate({
          appName: identity.displayName,
          about: () => app.showAboutPanel(),
          newWindow: () => void windows.openInstance(null, BrowserWindow.getFocusedWindow()),
          command: command => {
            if (windows.closing) return
            const focused = BrowserWindow.getFocusedWindow()
            const target = menuTarget(command, focused ? windows.roleOf(focused.id)?.kind : undefined)
            if (target === 'main') windows.pushTo(windows.showMain().id, 'app.command', command)
            else if (focused && target === 'window') windows.closeGracefully(focused)
            else if (focused && target === 'page') windows.pushTo(focused.id, 'app.command', command)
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
  void attachUpdates().catch((error: unknown) =>
    log.warn('updates', 'updater unavailable', { error: String(error) }),
  )
  // The backend's start needs the user's PATH (the launcher finds its tools there); the window does not.
  void shellPath.then(() => backends.get(backends.primary).connect())
}

function exitNow(): void {
  app.exit(0)
}

function readStamp(path: string): JsonRecord | null {
  return readJson(path, s.jsonObject)
}
