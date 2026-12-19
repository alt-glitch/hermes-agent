/**
 * The one table of IPC channels between the renderer and the main process.
 *
 * Each row is a name, a direction, a schema for what the renderer sends, and the type of what main
 * answers or pushes. The preload bridge, main's handler registration and the renderer's types are
 * all derived from this table, so a channel cannot exist on one side only.
 *
 * - `invoke`: renderer asks, main answers (a promise in the renderer).
 * - `send`: renderer tells main, no answer.
 * - `push`: main tells the renderer.
 */

import * as s from './schema.ts'
import { groupPending } from './group.ts'
import type {
  BackendStatus,
  ConnectResult,
  DeepLink,
  DesktopSettings,
  FileContent,
  FindResult,
  AppCommand,
  PickedFile,
  ProfileId,
  ProfileChoiceView,
  UpdateStatus,
  WindowState,
} from './types.ts'
import { id, invoke, out, path, profileId, push, send, windowTarget } from './define.ts'
import { editChannels } from './features/edit.ts'
import { powerChannels } from './features/power.ts'
import { fsChannels } from './features/fs.ts'
import { gitChannels } from './features/git.ts'
import { preferencesChannels } from './features/preferences.ts'
import { desktopPluginChannels } from './features/plugins.ts'
import { connectionsChannels } from './features/connections.ts'
import { runtimeChannels } from './features/runtime.ts'
import { terminalChannels } from './features/terminal.ts'
import { windowChannels } from './features/windows.ts'
import { appearanceChannels } from './features/appearance.ts'
import { gatewayServiceChannels } from './features/gateway.ts'
import { browserChannels } from './features/browser.ts'
import { trayChannels } from './features/tray.ts'
import { telemetryChannels } from './features/telemetry.ts'
import { notifyChannels } from './features/notify.ts'
import { uninstallChannels } from './features/uninstall.ts'
import { mcpOAuthChannels } from './features/mcp-oauth.ts'
import { userDeviceChannels } from './features/user-device.ts'

const fileFilters = s.optional(
  s.array(
    s.object({ name: s.string({ max: 200 }), extensions: s.array(s.string({ max: 32 }), { max: 64 }) }),
    {
      max: 32,
    },
  ),
)

export const coreChannels = {
  // The backend: main finds or starts it; the renderer dials it with what `backend.connect` returns.
  'backend.status': invoke(s.none, out<BackendStatus>()),
  'backend.connect': invoke(
    s.object({ profile: s.optional(profileId), retry: s.optional(s.boolean) }),
    out<ConnectResult>(),
  ),
  'backend.retry': invoke(s.none, out<BackendStatus>()),
  /**
   * "Restart Hermes" (`main`'s backend-stopped toast, and after a code-skew answer): dial again,
   * asking for the running server to be replaced (`gateway attach --recover`).
   */
  'backend.recycle': invoke(s.object({ profile: s.optional(profileId) }), out<ConnectResult>()),
  /** A ready backend stopped answering (three missed health probes, 5 s apart): `main`'s toast. */
  'backend.exited':
    push(
      out<{ readonly profile: ProfileId; readonly code: number | null; readonly signal: string | null }>(),
    ),
  /** While `held` by an update: start the local backend now (the user's choice, logged). */
  /** Start over the update hold the user was shown (its process); false if another holds now. */
  'backend.startAnyway': invoke(s.object({ pid: s.number({ int: true, min: 1 }) }), out<boolean>()),
  'backend.changed': push(out<BackendStatus>()),

  // The app as a whole.
  'app.activeWork': send(
    s.union(
      s.object({ unsavedFiles: s.boolean }),
      s.object({
        count: s.number({ int: true, min: 0, max: 10_000 }),
        titles: s.array(s.string({ max: 500 }), { max: 50 }),
        /** Speech is reading this window's reply aloud. */
        voiceActive: s.optional(s.boolean),
      }),
    ),
  ),
  'app.quit': send(s.none),
  'app.relaunch': send(s.none),
  'app.deepLinkReady': send(s.none),
  'app.deepLink': push(out<DeepLink>()),
  'app.command': push(out<AppCommand>()),

  // The window the call comes from, and other windows.
  /** `toggleMaximize` is the maximize/restore button: it restores a maximized window. */
  'window.control': send(
    s.object({
      action: s.literal(
        'minimize',
        'maximize',
        'unmaximize',
        'toggleMaximize',
        'close',
        'fullscreen',
        'devtools',
      ),
    }),
  ),
  /** The window's state now, for a page that draws the buttons before any `window.changed`. */
  'window.state': invoke(s.none, out<WindowState>()),
  'window.openSession': invoke(
    s.object({
      sessionId: s.string({ min: 1, max: 200 }),
      profile: s.optional(profileId),
      target: s.optional(windowTarget),
    }),
    out<void>(),
  ),
  'window.openInTerminal': invoke(
    s.object({
      sessionId: s.string({ min: 1, max: 256, pattern: /^[^\s\p{Cc}]+$/u }),
      profile: profileId,
      cwd: s.nullable(path),
    }),
    out<void>(),
  ),
  'window.setAppearance': send(
    s.object({
      theme: s.literal('system', 'light', 'dark'),
      titleBarColor: s.optional(s.string({ max: 32 })),
      symbolColor: s.optional(s.string({ max: 32 })),
    }),
  ),
  'window.find': send(
    s.object({ text: s.string({ min: 1, max: 1000 }), forward: s.boolean, next: s.boolean }),
  ),
  'window.stopFind': send(s.none),
  'window.changed': push(out<WindowState>()),
  'window.found': push(out<FindResult>()),

  // The operating system around the app.
  'shell.openExternal': invoke(s.object({ url: s.string({ min: 1, max: 8192 }) }), out<boolean>()),
  'image.save': invoke(
    s.object({ url: s.string({ min: 1, max: 8192, pattern: /^https?:\/\//i }) }),
    out<boolean>(),
  ),
  'shell.reveal': send(s.object({ path })),
  /**
   * Open a profile's folder on this computer in the file manager, made if missing (main's
   * `fs:logsRoot` + `fs:openDir`): `logs` for a failed chat's "Open logs", `home` for "Open Hermes
   * folder". The renderer names the profile that owns the chat, never a path (main #119080).
   */
  'shell.openProfileFolder': invoke(
    s.object({ profile: profileId, folder: s.literal('logs', 'home') }),
    out<{ readonly ok: true } | { readonly ok: false; readonly error: string }>(),
  ),
  'dialog.open': invoke(
    s.object({
      mode: s.literal('files', 'directory'),
      multiple: s.boolean,
      title: s.optional(s.string({ max: 200 })),
      filters: fileFilters,
    }),
    out<readonly PickedFile[]>(),
  ),
  'dialog.save': invoke(
    s.object({ defaultName: s.string({ max: 255 }), filters: fileFilters }),
    out<string | null>(),
  ),
  'file.read': invoke(s.object({ path }), out<FileContent>()),
  // Only the native dialog chooses the destination. Remote delivery bytes
  // travel one requested chunk at a time through the initiating window.
  'file.save': invoke(
    s.object({
      id,
      gateway: id,
      generation: s.number({ int: true, min: 0 }),
      name: s.string({ min: 1, max: 4096 }),
      path: s.nullable(path),
    }),
    out<boolean>(),
  ),
  'file.next': push(out<{ readonly id: string; readonly offset: number }>()),
  'file.part': send(
    s.union(
      s.object({ id, error: s.string({ min: 1, max: 2048 }) }),
      s.object({
        id,
        offset: s.number({ int: true, min: 0, max: 256 << 20 }),
        size: s.number({ int: true, min: 0, max: 256 << 20 }),
        data: s.string({ max: 1_398_104 }),
      }),
    ),
  ),
  'file.write': invoke(s.object({ path, text: s.string({ max: 64 << 20 }) }), out<void>()),
  'clipboard.writeText': send(s.object({ text: s.string({ max: 16 << 20 }) })),
  'clipboard.readText': invoke(s.none, out<string>()),
  /**
   * The clipboard's image as PNG bytes, null when it has none (main's `saveClipboardImage`; under WSL
   * the Windows clipboard's): the composer attaches it as a pasted file.
   */
  'clipboard.readImage': invoke(s.none, out<Uint8Array<ArrayBuffer> | null>()),
  'clipboard.writeImage': invoke(
    s.object({ dataUrl: s.string({ max: 64 << 20, pattern: /^data:image\/(png|jpeg|webp|gif);base64,/ }) }),
    out<void>(),
  ),
  'permission.microphone': invoke(s.none, out<boolean>()),

  'group.pending': groupPending,
  'profile.readDefault': invoke(windowTarget, out<ProfileChoiceView>()),
  'profile.changeDefault': invoke(
    s.object({
      target: windowTarget,
      change: s.union(
        s.object({ kind: s.literal('choose'), profile: profileId }),
        s.object({ kind: s.literal('moved'), profile: profileId, to: s.nullable(profileId) }),
      ),
    }),
    out<ProfileChoiceView>(),
  ),
  'profile.defaultChanged': push(out<ProfileChoiceView>()),

  // Preferences main applies itself.
  'settings.get': invoke(s.none, out<DesktopSettings>()),
  'settings.set': invoke(
    s.object({
      minimizeToTray: s.optional(s.boolean),
      keepAwake: s.optional(s.literal('off', 'while-working', 'always')),
      zoomLevel: s.optional(s.number({ min: -9, max: 9 })),
      backgroundPrestage: s.optional(s.boolean),
      disableF12: s.optional(s.boolean),
      projectDir: s.optional(s.nullable(path)),
      dataUrlReadMaxMb: s.optional(s.number({ int: true, min: 1, max: 4096 })),
    }),
    out<DesktopSettings>(),
  ),
  'settings.changed': push(out<DesktopSettings>()),

  // The app updating itself.
  'updates.status': invoke(s.none, out<UpdateStatus>()),
  'updates.check': invoke(s.object({ force: s.boolean }), out<UpdateStatus>()),
  'updates.apply': invoke(s.none, out<UpdateStatus>()),
  'updates.changed': push(out<UpdateStatus>()),

  // The desktop log.
  'log.write': send(
    s.object({
      level: s.literal('debug', 'info', 'warn', 'error'),
      message: s.string({ max: 20_000 }),
      source: s.optional(s.string({ max: 200 })),
    }),
  ),
  'log.reveal': send(s.none),
  /** desktop.log's path and newest lines (200; main's `hermes:logs:recent`): the boot failure screen shows them. */
  'log.recent': invoke(s.none, out<{ readonly path: string; readonly lines: readonly string[] }>()),
} as const

/** Every channel: the core rows above and each feature's own table. */
export const channels = {
  ...coreChannels,
  ...runtimeChannels,
  ...preferencesChannels,
  ...desktopPluginChannels,
  ...editChannels,
  ...powerChannels,
  ...windowChannels,
  ...connectionsChannels,
  ...terminalChannels,
  ...gitChannels,
  ...fsChannels,
  ...appearanceChannels,
  ...gatewayServiceChannels,
  ...browserChannels,
  ...trayChannels,
  ...telemetryChannels,
  ...notifyChannels,
  ...uninstallChannels,
  ...mcpOAuthChannels,
  ...userDeviceChannels,
} as const

export type Channels = typeof channels

/** A guard that checks: `name` is a row of the channel table. */
export const isChannelName = (name: string): name is keyof Channels => Object.hasOwn(channels, name)
