/**
 * Minimize to tray: with the setting on and a tray the desktop can show, closing or minimizing
 * the main window hides it behind a tray icon ("Show Hermes", "Quit Hermes"). Linux desktops
 * without a StatusNotifier host (stock GNOME) accept a tray icon and never show it, so there the
 * host is checked first; without one the windows behave as usual, never stranded invisible.
 */

import { Menu, nativeImage, Tray } from 'electron'
import type { ChildRegistry } from './children.ts'
import type { Logger } from './log.ts'

export interface TrayDeps {
  readonly platform: NodeJS.Platform
  readonly iconPath: string
  readonly children: ChildRegistry
  readonly log: Logger
  readonly show: () => void
  readonly quit: () => void
}

export class TrayMode {
  readonly #deps: TrayDeps
  #tray: Tray | null = null
  #enabled = false

  constructor(deps: TrayDeps) {
    this.#deps = deps
  }

  /** Whether closing or minimizing the main window should hide it now. */
  get hides(): boolean {
    return this.#enabled && this.#tray !== null
  }

  async apply(enabled: boolean): Promise<void> {
    this.#enabled = enabled
    if (!enabled) {
      // A Linux StatusNotifier item stays exported after destroy, so a second Tray in this
      // process would never show: keep the icon until quit and only stop hiding into it.
      if (this.#deps.platform !== 'linux') this.destroy()
      return
    }
    if (this.#tray !== null) return
    if (this.#deps.platform === 'linux' && !(await this.#linuxHost())) {
      this.#deps.log.info('tray', 'no StatusNotifier host; windows close as usual')
      return
    }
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
    this.#tray?.destroy()
    this.#tray = null
  }

  /** Asks the session bus whether a StatusNotifierWatcher is running. */
  async #linuxHost(): Promise<boolean> {
    try {
      const child = this.#deps.children.spawn(
        'tray host check',
        'dbus-send',
        [
          '--session',
          '--print-reply',
          '--dest=org.freedesktop.DBus',
          '/org/freedesktop/DBus',
          'org.freedesktop.DBus.NameHasOwner',
          'string:org.kde.StatusNotifierWatcher',
        ],
        { stdio: ['ignore', 'pipe', 'ignore'] },
      )
      let out = ''
      child.process.stdout?.on('data', (chunk: Buffer) => (out += chunk.toString('utf8')))
      const code = await child.process.exited
      return code === 0 && /boolean true/.test(out)
    } catch {
      return false
    }
  }
}
