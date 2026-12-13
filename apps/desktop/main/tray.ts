/**
 * Minimize to tray: with the setting on and a tray the desktop can show, closing or minimizing
 * the main window hides it behind a tray icon ("Show Hermes", "Quit Hermes"). Linux desktops
 * without a StatusNotifier host (stock GNOME) accept a tray icon and never show it, so there the
 * host is checked first; without one the windows behave as usual, never stranded invisible. The
 * host is watched while the icon is in use: if the panel goes away, a hidden window comes back and
 * the windows close as usual again (main's tray-host.ts).
 */

import type { TrayStatus } from '@hermes/desktop-ipc'
import { Menu, nativeImage, Tray } from 'electron'
import { text } from 'node:stream/consumers'
import type { Child, ChildRegistry } from './children.ts'
import type { FeatureHandlers } from './handlers.ts'
import type { Logger } from './log.ts'

export interface TrayDeps {
  readonly platform: NodeJS.Platform
  readonly iconPath: string
  readonly children: ChildRegistry
  readonly log: Logger
  readonly show: () => void
  /** Shows the main window again if tray mode hid it (the tray host went away). */
  readonly reveal: () => void
  readonly quit: () => void
  /** After each settled change, with what is now true (`tray.changed`). */
  readonly changed: (status: TrayStatus) => void
}

const WATCHER = 'org.kde.StatusNotifierWatcher'
const LOST = /member=(NameOwnerChanged|StatusNotifierHostUnregistered)\b/

export class TrayMode {
  readonly #deps: TrayDeps
  #tray: Tray | null = null
  #enabled = false
  /** `dbus-monitor` on the tray host while tray mode is on (Linux). */
  #watch: Child | null = null
  /** Changes run one at a time: every settings write re-applies, and two overlapping enables
   * would each see no tray while the host check runs and create two icons. */
  #queue: Promise<void> = Promise.resolve()

  constructor(deps: TrayDeps) {
    this.#deps = deps
  }

  /** Whether closing or minimizing the main window should hide it now. */
  get hides(): boolean {
    return this.#enabled && this.#tray !== null
  }

  get status(): TrayStatus {
    return { enabled: this.#enabled, available: this.#tray !== null }
  }

  /** `persist` stores the choice and re-applies the settings, which queues the change here. */
  handlers(persist: (enabled: boolean) => Promise<void>): Pick<FeatureHandlers, 'tray.status' | 'tray.set'> {
    return {
      'tray.status': () => this.status,
      'tray.set': async ({ enabled }) => {
        await persist(enabled)
        await this.#queue
        return this.status
      },
    }
  }

  /** Turns tray mode on or off; resolves once this change (and any before it) has settled. */
  apply(enabled: boolean): Promise<void> {
    this.#queue = this.#queue.then(() => this.#change(enabled))
    return this.#queue
  }

  async #change(enabled: boolean): Promise<void> {
    const before = this.status
    try {
      await this.#apply(enabled)
    } catch (error) {
      // A tray that cannot be made leaves ordinary windows; the next change tries again.
      this.#deps.log.warn('tray', 'tray change failed', { error: String(error) })
    }
    const after = this.status
    if (after.enabled !== before.enabled || after.available !== before.available) this.#deps.changed(after)
  }

  async #apply(enabled: boolean): Promise<void> {
    this.#enabled = enabled
    if (!enabled) {
      this.#unwatch()
      // A Linux StatusNotifier item stays exported after destroy, so a second Tray in this
      // process would never show: keep the icon until quit and only stop hiding into it.
      if (this.#deps.platform !== 'linux') this.destroy()
      return
    }
    if (this.#deps.platform === 'linux') {
      if (this.#watch !== null) return
      // Watch first, then ask: a host that leaves after the answer is still seen.
      this.#watchHost()
      if (!(await this.#linuxHost())) {
        this.#unwatch()
        this.destroy()
        this.#deps.log.info('tray', 'no StatusNotifier host; windows close as usual')
        return
      }
    }
    if (this.#tray !== null) return
    const icon = nativeImage.createFromPath(this.#deps.iconPath)
    if (icon.isEmpty()) return this.#deps.log.warn('tray', 'no tray icon', { path: this.#deps.iconPath })
    const size = this.#deps.platform === 'darwin' ? 18 : 24
    const tray = new Tray(icon.resize({ width: size, height: size }))
    tray.setToolTip('Hermes')
    tray.setContextMenu(
      Menu.buildFromTemplate([
        { label: 'Show Hermes', click: this.#deps.show },
        { type: 'separator' },
        { label: 'Quit Hermes', click: this.#deps.quit },
      ]),
    )
    // A single click on macOS opens the menu, as there.
    if (this.#deps.platform !== 'darwin') tray.on('click', this.#deps.show)
    tray.on('double-click', this.#deps.show)
    this.#tray = tray
  }

  destroy(): void {
    this.#unwatch()
    this.#tray?.destroy()
    this.#tray = null
  }

  /** Asks the session bus whether a panel registered as tray host with the StatusNotifier
   * watcher (a watcher alone shows nothing). No watcher, no host, or no answer in 2 s: false. */
  async #linuxHost(): Promise<boolean> {
    try {
      const child = this.#deps.children.spawn(
        'tray host check',
        'dbus-send',
        [
          '--session',
          '--print-reply',
          '--reply-timeout=2000',
          `--dest=${WATCHER}`,
          '/StatusNotifierWatcher',
          'org.freedesktop.DBus.Properties.Get',
          `string:${WATCHER}`,
          'string:IsStatusNotifierHostRegistered',
        ],
        { stdio: ['ignore', 'pipe', 'ignore'] },
      )
      // Read to the end first: the exit can be reported before the last output arrives.
      const [out, code] = await Promise.all([
        child.process.stdout ? text(child.process.stdout) : '',
        child.process.exited,
      ])
      return code === 0 && /boolean true/.test(out)
    } catch {
      return false
    }
  }

  /** Follows the watcher's owner and its host: either leaving, or the monitor ending, is a loss. */
  #watchHost(): void {
    let child: Child
    try {
      child = this.#deps.children.spawn(
        'tray host watch',
        'dbus-monitor',
        [
          '--session',
          `type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='${WATCHER}'`,
          `type='signal',interface='${WATCHER}',member='StatusNotifierHostUnregistered'`,
        ],
        { stdio: ['ignore', 'pipe', 'ignore'] },
      )
    } catch {
      return
    }
    this.#watch = child
    let tail = ''
    child.process.stdout?.on('data', (chunk: Buffer) => {
      tail = (tail + chunk.toString('utf8')).slice(-512)
      if (LOST.test(tail)) this.#hostLost(child)
    })
    void child.process.exited.then(() => this.#hostLost(child))
  }

  #unwatch(): void {
    const child = this.#watch
    this.#watch = null
    child?.process.kill('SIGTERM')
  }

  /** The panel went away: nothing can bring a hidden window back, so show it and stop hiding. */
  #hostLost(child: Child): void {
    if (this.#watch !== child) return
    this.#queue = this.#queue.then(() => this.#forget(child))
  }

  #forget(child: Child): void {
    if (this.#watch !== child) return
    const before = this.status
    this.destroy()
    this.#deps.log.info('tray', 'the tray host went away; windows close as usual')
    this.#deps.reveal()
    if (before.available) this.#deps.changed(this.status)
  }
}
