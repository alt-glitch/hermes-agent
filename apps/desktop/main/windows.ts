/**
 * The app's windows. Owns the one creation policy (sandboxed, isolated, no Node, our preload,
 * shown on first paint; per-kind differences in `windows/kinds.ts`), the registry of which
 * windows are ours and what each is, the per-window shortcuts and zoom, the messages between
 * windows, and the answer to "is this IPC sender one of our pages".
 *
 * The main window and the pop-outs (session, instance, browser) live here; the HUD, quick entry,
 * pet and wake cue have their own modules in `windows/`, which open their windows through `open`.
 */

import { BrowserWindow, screen } from 'electron'
import type { IpcMainEvent, IpcMainInvokeEvent, WebContents } from 'electron'
import { pathToFileURL } from 'node:url'
import { bootArgument } from '@hermes/desktop-ipc'
import type {
  BootFacts,
  Caller,
  Connection,
  PayloadOf,
  ProfileId,
  PushName,
  WindowKind,
  WindowRole,
} from '@hermes/desktop-ipc'
import { BROWSER_SIZE, cascaded, defaultBounds, restoredBounds } from './geometry.ts'
import type { Screen } from './geometry.ts'
import type { Bounds, Rect } from './geometry.ts'
import { errorPageUrl } from './error-page.ts'
import { push } from './ipc.ts'
import type { Logger } from './log.ts'
import type { Settings } from './settings.ts'
import type { WindowLook } from './translucency.ts'
import { shortcutFor } from './shortcuts.ts'
import { keepZoom } from './zoom-reassert.ts'
import { KINDS, windowOptions } from './windows/kinds.ts'
import { WindowRegistry } from './windows/registry.ts'
import { WindowSizing } from './windows/sizing.ts'
import type { SizeMode } from './windows/sizing.ts'
import { windowState } from './windows/control.ts'

/** Where the renderer comes from: a dev server URL, or the built `index.html`. */
export type RendererSource =
  | { readonly kind: 'url'; readonly url: string }
  | { readonly kind: 'file'; readonly path: string }

export interface WindowsDeps {
  readonly platform: NodeJS.Platform
  readonly renderer: RendererSource
  readonly preload: string
  readonly settings: Settings
  readonly log: Logger
  readonly facts: (role: WindowRole) => BootFacts
  /** An app window's backing, material and opacity (`translucency.ts`). */
  readonly look: Pick<WindowLook, 'options' | 'born'>
  /** Decides what closing the main window does: hide it (tray), close it, or quit the app. */
  readonly mainClose: () => 'hide' | 'close' | 'quit'
  readonly requestQuit: () => void
  /** Whether minimizing the main window hides it to the tray. */
  readonly minimizeHides: () => boolean
  readonly onWindowClosed: (windowId: number) => void
  readonly onZoom: (level: number) => void
  /** A window's renderer went away (shared metrics count a crash, `telemetry.ts`). */
  readonly onRendererGone?: (windowId: number, reason: string) => void
  /** An app window was made (its background throttling is a runtime dial: `stream-throttle.ts`). */
  readonly onAppWindow?: (window: BrowserWindow) => void
}

/** Helper windows that render state the main window publishes. */
export type Subscriber = 'pet' | 'quick-entry'

const ZOOM_STEP = 0.1
const REVEAL_FALLBACK_MS = 10_000
const CLOSE_GRACE_MS = 1500
const SESSION_SIZE = 900

export const workAreas = (): Rect[] => screen.getAllDisplays().map(d => d.workArea)
const screens = (): Screen[] => screen.getAllDisplays().map(({ workArea, bounds }) => ({ workArea, bounds }))

/** Brings a window to the front with the keyboard, restoring it if minimized. */
export function focusWindow(window: BrowserWindow): void {
  if (window.isMinimized()) window.restore()
  window.show()
  window.focus()
}

export class Windows {
  readonly #deps: WindowsDeps
  readonly #registry = new WindowRegistry<BrowserWindow>()
  readonly #published = new Map<Subscriber, string>()
  /** Windows whose first paint is on screen (a launch link restores only those). */
  readonly #revealed = new WeakSet<BrowserWindow>()
  readonly #dirty = new Set<number>()
  readonly #sizing = new WindowSizing()
  /** Pages that hold F12 for a keybinding of their own. */
  readonly #f12Claims = new Set<number>()
  readonly #appUrlPrefix: string
  #main: BrowserWindow | null = null
  #closing = false

  constructor(deps: WindowsDeps) {
    this.#deps = deps
    this.#appUrlPrefix =
      deps.renderer.kind === 'url'
        ? new URL('.', deps.renderer.url).href
        : new URL('.', pathToFileURL(deps.renderer.path)).href
  }

  get main(): BrowserWindow | null {
    return this.#main
  }

  /** True once the quit has started closing every window: nothing may reopen or re-show one. */
  get closing(): boolean {
    return this.#closing
  }

  /**
   * `hermes://launch`: restores and focuses the main window once it has been revealed (the repair
   * page included, main 2665dca7d1); one still booting is left to its own reveal (81b193e757).
   */
  activateMain(): void {
    const main = this.#main
    if (main !== null && !main.isDestroyed() && this.#revealed.has(main)) focusWindow(main)
  }

  /** Shows the main window, creating it if there is none. */
  showMain(): BrowserWindow {
    const existing = this.#main
    if (existing !== null && !existing.isDestroyed()) {
      focusWindow(existing)
      return existing
    }
    const saved = this.#deps.settings.window.get()
    const bounds =
      saved === null
        ? defaultBounds(screen.getPrimaryDisplay().workArea)
        : restoredBounds(saved, screens(), this.#deps.platform)
    const window = this.open({ kind: 'main' }, bounds)
    this.#main = window
    if (saved?.isMaximized) window.maximize()
    let timer: ReturnType<typeof setTimeout> | undefined
    const persist = (): void => {
      clearTimeout(timer)
      timer = setTimeout(() => this.#persistGeometry(window), 250)
    }
    window.on('resize', persist)
    window.on('move', persist)
    window.on('close', event => {
      this.#persistGeometry(window)
      const policy = this.#deps.mainClose()
      if (policy === 'close') {
        if (this.protectEdits(window.id)) event.preventDefault()
        return
      }
      event.preventDefault()
      if (policy === 'hide') window.hide()
      else this.#deps.requestQuit()
    })
    // Hide after the minimize settles, not inside it: hiding mid-minimize wedges the restore on Windows.
    window.on('minimize', () =>
      setImmediate(() => {
        if (!window.isDestroyed() && window.isMinimized() && this.#deps.minimizeHides()) window.hide()
      }),
    )
    window.on('closed', () => {
      clearTimeout(timer)
      if (this.#main === window) this.#main = null
    })
    return window
  }

  /** Session IDs and profile names can coincide on unrelated gateways. */
  openSession(
    sessionId: string,
    profile: ProfileId,
    target: Pick<Connection, 'gateway' | 'generation'>,
  ): BrowserWindow {
    const open = this.#find(
      r =>
        r.kind === 'session' &&
        r.sessionId === sessionId &&
        r.profile === profile &&
        r.target?.gateway === target.gateway &&
        r.target.generation === target.generation,
    )
    if (open !== null) return open
    const area = screen.getPrimaryDisplay().workArea
    return this.open(
      { kind: 'session', sessionId, profile, target },
      { width: Math.min(SESSION_SIZE, area.width), height: Math.min(SESSION_SIZE, area.height) },
    )
  }

  /** A peer of the main window, stepped off the window it was asked from. */
  openInstance(profile: ProfileId | null, source: BrowserWindow | null): BrowserWindow {
    const from = source !== null && !source.isDestroyed() ? source : this.#main
    const bounds: Bounds =
      from !== null && !from.isDestroyed()
        ? cascaded(from.getBounds(), screens(), this.#deps.platform)
        : defaultBounds(screen.getPrimaryDisplay().workArea)
    return this.open({ kind: 'instance', profile }, bounds)
  }

  /** One window per browser tab; when it closes every window hears the tab id, to dock it again. */
  openBrowser(tabId: string): BrowserWindow {
    const open = this.#find(r => r.kind === 'browser' && r.tabId === tabId)
    if (open !== null) return open
    const area = screen.getPrimaryDisplay().workArea
    const window = this.open(
      { kind: 'browser', tabId },
      { width: Math.min(BROWSER_SIZE.width, area.width), height: Math.min(BROWSER_SIZE.height, area.height) },
    )
    window.on('closed', () => {
      if (!this.#closing) this.broadcast('window.browserClosed', tabId)
    })
    return window
  }

  /** The caller of an IPC event, if it is the top frame of one of our windows showing our page. */
  trust(event: IpcMainEvent | IpcMainInvokeEvent): Caller | null {
    const frame = event.senderFrame
    if (frame === null || frame.parent !== null) return null
    const window = BrowserWindow.fromWebContents(event.sender)
    if (window === null || !this.#registry.has(window.id)) return null
    return frame.url.startsWith(this.#appUrlPrefix) ? { windowId: window.id } : null
  }

  /** Whether `url` is our own renderer page (navigation inside the app). */
  isAppUrl(url: string): boolean {
    return url.startsWith(this.#appUrlPrefix)
  }

  window(windowId: number): BrowserWindow | null {
    return this.#registry.get(windowId)?.handle ?? null
  }

  roleOf(windowId: number): WindowRole | null {
    return this.#registry.get(windowId)?.role ?? null
  }

  /** Every live app window (main, session, instance, browser): the ones whose look follows translucency. */
  appWindows(): BrowserWindow[] {
    return this.#registry
      .live()
      .filter(entry => KINDS[entry.role.kind].surface === 'app')
      .map(entry => entry.handle)
  }

  ofKind(kind: WindowKind): BrowserWindow[] {
    return this.#registry.ofKind(kind).map(entry => entry.handle)
  }

  ids(): readonly number[] {
    return this.#registry.live().map(entry => entry.handle.id)
  }

  pushTo<K extends PushName>(windowId: number, channel: K, payload: PayloadOf<K>): void {
    const window = this.window(windowId)
    if (window !== null) push(window.webContents, channel, payload)
  }

  broadcast<K extends PushName>(channel: K, payload: PayloadOf<K>): void {
    for (const { handle } of this.#registry.live()) push(handle.webContents, channel, payload)
  }

  /** Passes JSON text from one of our windows to every other one; nothing from a stranger. */
  relay(from: number, payload: string): void {
    const role = this.roleOf(from)
    if (role === null) return
    for (const target of this.#registry.relayTargets(from)) {
      push(target.webContents, 'window.relayed', { from: role.kind, payload })
    }
  }

  /** Keeps the latest state for a helper kind and hands it to its windows now and on every load. */
  publish(to: Subscriber, state: string): void {
    this.#published.set(to, state)
    for (const window of this.ofKind(to)) push(window.webContents, 'window.published', state)
  }

  applyZoom(level: number): void {
    for (const { handle, role } of this.#registry.live()) {
      if (KINDS[role.kind].zoom) handle.webContents.setZoomLevel(level)
    }
  }

  reportEdits(id: number, dirty: boolean) {
    if (dirty) this.#dirty.add(id)
    else this.#dirty.delete(id)
  }

  /** Stop a specific close, or an app-wide quit, at the first window that needs review. */
  protectEdits(id?: number): boolean {
    for (const owner of this.#dirty) {
      if (id !== undefined && owner !== id) continue
      const window = this.window(owner)
      if (!window) continue
      focusWindow(window)
      this.pushTo(owner, 'app.command', 'review-unsaved')
      return true
    }
    return false
  }

  /** Asks the page to close, and takes the window away if it has not let go within the grace. */
  closeGracefully(window: BrowserWindow): void {
    if (window.isDestroyed() || this.protectEdits(window.id)) return
    const deadline = setTimeout(() => {
      if (!window.isDestroyed() && !this.protectEdits(window.id)) window.destroy()
    }, CLOSE_GRACE_MS)
    window.once('closed', () => clearTimeout(deadline))
    window.close()
  }

  /** Closes every window for the quit; the main window's close policy no longer applies. */
  destroyAll(): void {
    this.#closing = true
    for (const { handle } of this.#registry.live()) {
      this.#persistGeometry(handle)
      handle.destroy()
    }
  }

  /**
   * Opens a window of `role` at `bounds` under the one creation policy. `onReveal` runs once the
   * first paint is on screen (for `manual` kinds, when the owner shows it).
   */
  open(role: WindowRole, bounds: Bounds, onReveal?: (window: BrowserWindow) => void): BrowserWindow {
    const policy = KINDS[role.kind]
    const { platform } = this.#deps
    const app = policy.surface === 'app'
    const window = new BrowserWindow({
      ...windowOptions(role.kind, platform),
      ...(app ? this.#deps.look.options() : {}),
      ...bounds,
      webPreferences: {
        preload: this.#deps.preload,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        // The in-app browser's pages; every attach is checked and hardened in `browser.ts`.
        webviewTag: app,
        spellcheck: true,
        backgroundThrottling: !policy.background,
        autoplayPolicy: 'no-user-gesture-required',
        additionalArguments: [bootArgument(this.#deps.facts(role))],
      },
    })
    const id = window.id
    if (app) this.#deps.look.born(window)
    if (app) this.#deps.onAppWindow?.(window)
    this.#registry.add(window, role)
    if (policy.surface === 'overlay') this.#float(window, role.kind)
    this.#wire(window, role)
    if (role.kind !== 'main')
      window.on('close', event => {
        if (this.protectEdits(id)) event.preventDefault()
      })
    window.on('closed', () => {
      this.#dirty.delete(id)
      this.#registry.remove(id)
      this.#deps.onWindowClosed(id)
    })
    this.#reveal(window, role.kind, onReveal)
    void this.#load(window.webContents)
    return window
  }

  #find(match: (role: WindowRole) => boolean): BrowserWindow | null {
    const entry = this.#registry.live().find(e => match(e.role))
    if (entry === undefined) return null
    focusWindow(entry.handle)
    return entry.handle
  }

  #float(window: BrowserWindow, kind: WindowKind): void {
    const { platform } = this.#deps
    const policy = KINDS[kind]
    window.setAlwaysOnTop(true, platform === 'darwin' ? 'floating' : 'screen-saver')
    if (policy.allWorkspaces === 'always' || (policy.allWorkspaces === 'darwin' && platform === 'darwin')) {
      try {
        window.setVisibleOnAllWorkspaces(
          true,
          platform === 'darwin' ? { visibleOnFullScreen: true, skipTransformProcessType: true } : {},
        )
      } catch {
        // Not every window manager has workspaces.
      }
    }
    // Starting click-through matters: a transparent window whose page is slow or dead must not
    // sit over the desktop eating clicks. Linux forwards no mouse moves to an ignoring window, so
    // a window that must come back to life stays solid there.
    if (policy.clickThrough === 'always' || (policy.clickThrough === 'forwarding' && platform !== 'linux')) {
      window.setIgnoreMouseEvents(true, { forward: true })
    }
  }

  #reveal(window: BrowserWindow, kind: WindowKind, onReveal?: (window: BrowserWindow) => void): void {
    const policy = KINDS[kind]
    if (policy.reveal === 'manual') {
      if (onReveal !== undefined) window.once('ready-to-show', () => onReveal(window))
      return
    }
    let shown = false
    const reveal = (): void => {
      if (shown || window.isDestroyed()) return
      shown = true
      this.#revealed.add(window)
      if (policy.reveal === 'inactive') window.showInactive()
      else focusWindow(window)
      onReveal?.(window)
    }
    window.once('ready-to-show', reveal)
    // A page that never paints must not leave an invisible app, or an invisible click trap, behind.
    setTimeout(() => {
      if (shown || window.isDestroyed()) return
      if (policy.unpainted === 'show') reveal()
      else {
        this.#deps.log.warn('windows', `${kind} window never painted; closing it`)
        window.destroy()
      }
    }, REVEAL_FALLBACK_MS).unref()
  }

  async #load(contents: WebContents): Promise<void> {
    const { renderer, log } = this.#deps
    try {
      if (renderer.kind === 'url') await contents.loadURL(renderer.url)
      else await contents.loadFile(renderer.path)
    } catch (error) {
      log.error('windows', 'renderer failed to load', { error: String(error) })
    }
  }

  #wire(window: BrowserWindow, role: WindowRole): void {
    const contents = window.webContents
    const { platform, settings } = this.#deps
    const policy = KINDS[role.kind]
    const state = (): void => push(contents, 'window.changed', windowState(window))
    // One call per event: Electron types `on` as one overload per event name.
    window.on('focus', state)
    // When the window last took the focus: a close-tab or reload keyDown right after belongs to
    // the app that lost it (shortcuts.ts FOCUS_GRACE_MS).
    let focusedAt = 0
    window.on('focus', () => {
      focusedAt = Date.now()
    })
    window.on('blur', state)
    window.on('maximize', state)
    window.on('unmaximize', state)
    window.on('enter-full-screen', state)
    window.on('leave-full-screen', state)
    if (policy.zoom) keepZoom(window, () => settings.get().zoomLevel, platform)
    contents.on('did-finish-load', () => {
      if (policy.zoom) contents.setZoomLevel(settings.get().zoomLevel)
      const published =
        role.kind === 'pet' || role.kind === 'quick-entry' ? this.#published.get(role.kind) : undefined
      if (published !== undefined) push(contents, 'window.published', published)
    })
    contents.on('found-in-page', (_event, result) =>
      push(contents, 'window.found', {
        matches: result.matches,
        active: result.activeMatchOrdinal,
        final: result.finalUpdate,
      }),
    )
    contents.on('before-input-event', (event, input) => {
      const action = shortcutFor(
        input,
        platform === 'darwin' ? 'darwin' : platform === 'win32' ? 'win32' : 'linux',
        this.#f12Claims.has(contents.id) ? 'forward' : settings.get().disableF12 ? 'block' : 'devtools',
        Date.now() - focusedAt,
      )
      if (action === null) return
      event.preventDefault()
      if (action.kind === 'command') {
        if (action.command === 'close-tab' && policy.closeChord === 'window') this.closeGracefully(window)
        else push(contents, 'app.command', action.command)
      } else if (action.kind === 'devtools') toggleDevTools(contents)
      else if (action.kind === 'forward')
        push(contents, 'window.f12', {
          key: input.key,
          code: input.code,
          alt: input.alt,
          control: input.control,
          meta: input.meta,
          shift: input.shift,
          repeat: input.isAutoRepeat,
        })
      else if (action.kind === 'zoom' && policy.zoom) {
        this.#deps.onZoom(action.step === 0 ? 0 : contents.getZoomLevel() + action.step * ZOOM_STEP)
      }
    })
    contents.on('zoom-changed', (_event, direction) => {
      if (policy.zoom)
        this.#deps.onZoom(contents.getZoomLevel() + (direction === 'in' ? ZOOM_STEP : -ZOOM_STEP))
    })
    // A crashed app page reloads, but at most three times a minute, so a crash loop cannot spin.
    const crashes: number[] = []
    contents.on('render-process-gone', (_event, details) => {
      this.#dirty.delete(window.id)
      this.#deps.onRendererGone?.(window.id, details.reason)
      this.#deps.log.error('windows', 'renderer gone', {
        kind: role.kind,
        reason: details.reason,
        exitCode: details.exitCode,
      })
      if (!policy.reloadOnCrash) return
      const now = Date.now()
      crashes.push(now)
      while (crashes.length > 0 && (crashes[0] ?? now) < now - 60_000) crashes.shift()
      if (details.reason === 'clean-exit' || window.isDestroyed()) return
      if (crashes.length <= 3) contents.reload()
      else {
        void contents.loadURL(
          errorPageUrl({
            title: 'Hermes\u2019s window keeps crashing',
            description: `The page stopped ${crashes.length} times in a minute`,
            code: details.reason,
          }),
        )
      }
    })
    // The app's own page failing to load (a missing or damaged bundle) shows why, not a blank window.
    contents.on('did-fail-load', (_event, code, description, url, isMainFrame) => {
      if (!isMainFrame || code === -3 || !this.isAppUrl(url)) return
      this.#deps.log.error('windows', 'page failed to load', { code, description, url })
      void contents.loadURL(
        errorPageUrl({ description: 'The desktop UI could not be loaded', code: description, url }),
      )
    })
  }

  /** A page claims F12 for its own keybinding, or lets it go. */
  claimF12(windowId: number, claimed: boolean): void {
    const window = this.window(windowId)
    if (window === null) return
    const id = window.webContents.id
    if (!claimed) this.#f12Claims.delete(id)
    else if (!this.#f12Claims.has(id)) {
      this.#f12Claims.add(id)
      window.webContents.once('destroyed', () => this.#f12Claims.delete(id))
    }
  }

  /** The setup chat's size for the main window (`window.size`); other windows are refused. */
  size(windowId: number, mode: SizeMode): void {
    const window = this.#main
    if (window === null || window.isDestroyed() || window.id !== windowId) return
    this.#sizing.size(window, mode, bounds => screen.getDisplayMatching(bounds).workArea)
  }

  #persistGeometry(window: BrowserWindow): void {
    if (window !== this.#main || window.isDestroyed() || window.isMinimized()) return
    if (this.#sizing.appSized(window)) return
    const { x, y, width, height } = window.getNormalBounds()
    void this.#deps.settings.window
      .update(() => ({
        x,
        y,
        width,
        height,
        isMaximized: window.isMaximized(),
        boundsCapturedFullScreen: window.isFullScreen(),
      }))
      .catch(error => this.#deps.log.warn('windows', 'window state not saved', { error: String(error) }))
  }
}

export function toggleDevTools(contents: WebContents): void {
  if (contents.isDevToolsOpened()) contents.closeDevTools()
  else contents.openDevTools({ mode: 'detach' })
}
