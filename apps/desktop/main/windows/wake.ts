/**
 * The wake cue: a small click-through window at the top of the built-in display that shows the
 * wake word was heard (`detected`) and that speech is being captured (`capturing`). The page
 * fades itself out on `hidden`; the window hides after the fade and is kept for the next wake.
 *
 * macOS only, as in `main` (53b8f44e75, "notch wake indicator"): the cue is drawn to sit in the
 * notch of a Mac's built-in display; elsewhere there is no notch for it and nothing is shown.
 */

import { screen } from 'electron'
import type { BrowserWindow } from 'electron'
import type { WakeState } from '@hermes/desktop-ipc'
import { wakeBounds } from '../geometry.ts'
import type { Windows } from '../windows.ts'

const FADE_MS = 500

export class WakeCue {
  readonly #windows: Windows
  readonly #enabled: boolean
  #state: WakeState = 'hidden'
  #window: BrowserWindow | null = null
  #hideTimer: ReturnType<typeof setTimeout> | undefined

  constructor(windows: Windows, platform: NodeJS.Platform) {
    this.#windows = windows
    this.#enabled = platform === 'darwin'
  }

  get state(): WakeState {
    return this.#state
  }

  set(state: WakeState): void {
    if (!this.#enabled) return
    this.#state = state
    clearTimeout(this.#hideTimer)
    const window = this.#window
    if (state === 'hidden') {
      if (window === null) return
      this.#windows.pushTo(window.id, 'wake.state', state)
      this.#hideTimer = setTimeout(() => {
        if (this.#state === 'hidden' && !window.isDestroyed()) window.hide()
      }, FADE_MS)
      return
    }
    if (window === null) {
      this.#window = this.#spawn()
      return
    }
    window.setBounds(this.#bounds())
    this.#windows.pushTo(window.id, 'wake.state', state)
    window.showInactive()
  }

  #bounds(): ReturnType<typeof wakeBounds> {
    const display = screen.getAllDisplays().find(d => d.internal) ?? screen.getPrimaryDisplay()
    return wakeBounds(display.bounds)
  }

  #spawn(): BrowserWindow {
    const window = this.#windows.open({ kind: 'wake' }, this.#bounds(), shown => {
      if (this.#state !== 'hidden' && !shown.isDestroyed()) shown.showInactive()
    })
    // Every load hears the current state, including the first, which starts before any push could land.
    window.webContents.on('did-finish-load', () => this.#windows.pushTo(window.id, 'wake.state', this.#state))
    window.on('closed', () => {
      clearTimeout(this.#hideTimer)
      if (this.#window === window) this.#window = null
    })
    return window
  }
}
