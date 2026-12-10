/**
 * The app's windows: the main window and session pop-outs. Owns their creation policy (sandboxed,
 * isolated, no Node), where they open, their reveal on first paint, the per-window shortcuts and
 * zoom, and the answer to "is this IPC sender one of our pages".
 */

import { BrowserWindow, nativeTheme, screen } from 'electron'
import type { BrowserWindowConstructorOptions, IpcMainEvent, IpcMainInvokeEvent, WebContents } from 'electron'
import { pathToFileURL } from 'node:url'
import type { BootFacts, Caller, PayloadOf, ProfileId, PushName, WindowRole } from '@hermes/desktop-ipc'
import { BOOT_ARG } from '../preload/boot-arg.ts'
import { defaultBounds, MAIN_MIN, restoredBounds, SESSION_MIN } from './geometry.ts'
import { push } from './ipc.ts'
import type { Logger } from './log.ts'
import type { Settings } from './settings.ts'
import { shortcutFor } from './shortcuts.ts'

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
  /** Decides what closing the main window does: hide it (tray), close it, or quit the app. */
  readonly mainClose: () => 'hide' | 'close' | 'quit'
  readonly requestQuit: () => void
  /** Whether minimizing the main window hides it to the tray. */
  readonly minimizeHides: () => boolean
  readonly onWindowClosed: (windowId: number) => void
  readonly onZoom: (level: number) => void
}

const ZOOM_STEP = 0.1
const REVEAL_FALLBACK_MS = 10_000

export class Windows {
  readonly #deps: WindowsDeps
  readonly #roles = new Map<number, WindowRole>()
  readonly #appUrlPrefix: string
  #main: BrowserWindow | null = null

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

  /** Shows the main window, creating it if there is none. */
  showMain(): BrowserWindow {
    const existing = this.#main
    if (existing !== null && !existing.isDestroyed()) {
      if (existing.isMinimized()) existing.restore()
      existing.show()
      existing.focus()
      return existing
    }
    const window = this.#create({ kind: 'main' })
    this.#main = window
    const saved = this.#deps.settings.window.get()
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
      if (policy === 'close') return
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

  openSession(sessionId: string, profile: ProfileId | null): BrowserWindow {
    for (const [id, role] of this.#roles) {
      if (role.kind === 'session' && role.sessionId === sessionId && role.profile === profile) {
        const window = BrowserWindow.fromId(id)
        if (window !== null) {
          window.show()
          window.focus()
          return window
        }
      }
    }
    return this.#create({ kind: 'session', sessionId, profile })
  }

  /** The caller of an IPC event, if it is the top frame of one of our windows showing our page. */
  trust(event: IpcMainEvent | IpcMainInvokeEvent): Caller | null {
    const frame = event.senderFrame
    if (frame === null || frame.parent !== null) return null
    const window = BrowserWindow.fromWebContents(event.sender)
    if (window === null || !this.#roles.has(window.id)) return null
    return frame.url.startsWith(this.#appUrlPrefix) ? { windowId: window.id } : null
  }

  /** Whether `url` is our own renderer page (navigation inside the app). */
  isAppUrl(url: string): boolean {
    return url.startsWith(this.#appUrlPrefix)
  }

  window(windowId: number): BrowserWindow | null {
    return this.#roles.has(windowId) ? BrowserWindow.fromId(windowId) : null
  }

  ids(): readonly number[] {
    return [...this.#roles.keys()]
  }

  pushTo<K extends PushName>(windowId: number, channel: K, payload: PayloadOf<K>): void {
    const window = this.window(windowId)
    if (window !== null) push(window.webContents, channel, payload)
  }

  broadcast<K extends PushName>(channel: K, payload: PayloadOf<K>): void {
    for (const id of this.#roles.keys()) this.pushTo(id, channel, payload)
  }

  applyZoom(level: number): void {
    for (const id of this.#roles.keys()) this.window(id)?.webContents.setZoomLevel(level)
  }

  /** Closes every window for the quit; the main window's close policy no longer applies. */
  destroyAll(): void {
    for (const id of this.#roles.keys()) {
      const window = BrowserWindow.fromId(id)
      if (window !== null) {
        this.#persistGeometry(window)
        window.destroy()
      }
    }
  }

  #create(role: WindowRole): BrowserWindow {
    const { platform, settings } = this.#deps
    const isMain = role.kind === 'main'
    const area = screen.getPrimaryDisplay().workArea
    const saved = isMain ? settings.window.get() : null
    const bounds =
      saved === null
        ? isMain
          ? defaultBounds(area)
          : { width: Math.min(900, area.width), height: Math.min(900, area.height) }
        : restoredBounds(
            saved,
            screen.getAllDisplays().map(d => d.workArea),
            platform,
          )
    const min = isMain ? MAIN_MIN : SESSION_MIN
    const options: BrowserWindowConstructorOptions = {
      ...bounds,
      minWidth: min.width,
      minHeight: min.height,
      title: 'Hermes',
      show: false,
      backgroundColor: nativeTheme.shouldUseDarkColors ? '#111111' : '#f7f7f7',
      ...(platform === 'darwin'
        ? { titleBarStyle: 'hidden' }
        : platform === 'win32'
          ? { titleBarStyle: 'hidden' }
          : { frame: false }),
      webPreferences: {
        preload: this.#deps.preload,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        webviewTag: false,
        spellcheck: true,
        autoplayPolicy: 'no-user-gesture-required',
        additionalArguments: [`${BOOT_ARG}${encodeURIComponent(JSON.stringify(this.#deps.facts(role)))}`],
      },
    }
    const window = new BrowserWindow(options)
    const id = window.id
    this.#roles.set(id, role)
    this.#wire(window)
    window.on('closed', () => {
      this.#roles.delete(id)
      this.#deps.onWindowClosed(id)
    })
    const reveal = (): void => {
      if (!window.isDestroyed() && !window.isVisible()) window.show()
    }
    window.once('ready-to-show', reveal)
    // A page that never paints must not leave an invisible app behind.
    setTimeout(reveal, REVEAL_FALLBACK_MS).unref()
    void this.#load(window.webContents)
    return window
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

  #wire(window: BrowserWindow): void {
    const contents = window.webContents
    const { platform, settings } = this.#deps
    const state = (): void =>
      push(contents, 'window.changed', {
        focused: window.isFocused(),
        maximized: window.isMaximized(),
        fullscreen: window.isFullScreen(),
      })
    for (const event of [
      'focus',
      'blur',
      'maximize',
      'unmaximize',
      'enter-full-screen',
      'leave-full-screen',
    ] as const) {
      window.on(event as 'focus', state)
    }
    contents.on('did-finish-load', () => contents.setZoomLevel(settings.get().zoomLevel))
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
      )
      if (action === null) return
      event.preventDefault()
      if (action.kind === 'command') push(contents, 'app.command', action.command)
      else if (action.kind === 'devtools') toggleDevTools(contents)
      else if (action.kind === 'zoom') {
        this.#deps.onZoom(action.step === 0 ? 0 : contents.getZoomLevel() + action.step * ZOOM_STEP)
      }
    })
    contents.on('zoom-changed', (_event, direction) => {
      this.#deps.onZoom(contents.getZoomLevel() + (direction === 'in' ? ZOOM_STEP : -ZOOM_STEP))
    })
    // A crashed page reloads, but at most three times a minute, so a crash loop cannot spin.
    const crashes: number[] = []
    contents.on('render-process-gone', (_event, details) => {
      this.#deps.log.error('windows', 'renderer gone', { reason: details.reason, exitCode: details.exitCode })
      const now = Date.now()
      crashes.push(now)
      while (crashes.length > 0 && (crashes[0] ?? now) < now - 60_000) crashes.shift()
      if (details.reason !== 'clean-exit' && crashes.length <= 3 && !window.isDestroyed()) contents.reload()
    })
  }

  #persistGeometry(window: BrowserWindow): void {
    if (window !== this.#main || window.isDestroyed() || window.isMinimized()) return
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
