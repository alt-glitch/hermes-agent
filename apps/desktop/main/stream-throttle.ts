/**
 * Background throttling of the chat windows as a runtime dial (`main`'s stream-throttle.ts).
 *
 * A visible chat window must keep painting a live reply while it is blurred or behind another
 * window, but a hidden or minimized one need not paint at all, and a static
 * `backgroundThrottling: false` pins `document.visibilityState` to visible, turning every
 * visibility-gated poll and clock into an always-on timer: an idle, minimized Hermes burned ~20% of a
 * core around the clock (main 8ccb4c2cee). So the dial rides the turns the windows report
 * (`app.activeWork`): while any turn runs, every visible, unminimized chat window (and one whose
 * speech is reading the reply aloud) runs unthrottled; show, hide, minimize and restore re-apply it;
 * once every turn has settled, five seconds later (the last coalesced flush and the settle writes),
 * Chromium's default throttling returns.
 *
 * Native Wayland only: a fullscreen window sitting idle can be taken for occluded (main 3632f9173d,
 * aa58f39576), so there the fleet stays unthrottled while any window is fullscreen. Other platforms
 * keep the idle contract.
 */

export const RETHROTTLE_DELAY_MS = 5000

export interface ThrottledWindow {
  isDestroyed(): boolean
  isVisible(): boolean
  isMinimized(): boolean
  isFullScreen(): boolean
  on(
    event: 'closed' | 'show' | 'hide' | 'minimize' | 'restore' | 'enter-full-screen' | 'leave-full-screen',
    listener: () => void,
  ): void
  readonly webContents: {
    isDestroyed(): boolean
    getBackgroundThrottling(): boolean
    setBackgroundThrottling(allowed: boolean): void
  }
}

export interface ThrottleTimers {
  setTimeout(fn: () => void, ms: number): () => void
}

const realTimers: ThrottleTimers = {
  setTimeout: (fn, ms) => {
    const handle = setTimeout(fn, ms)
    return () => clearTimeout(handle)
  },
}

export class StreamThrottle {
  readonly #windows = new Set<ThrottledWindow>()
  readonly #voice = new WeakSet<ThrottledWindow>()
  readonly #timers: ThrottleTimers
  readonly #delayMs: number
  readonly #keepFullscreenPainting: boolean
  #unthrottled = false
  #busy = false
  #cancelTrailing: (() => void) | null = null

  constructor(options: { keepFullscreenPainting?: boolean; timers?: ThrottleTimers; delayMs?: number } = {}) {
    this.#timers = options.timers ?? realTimers
    this.#delayMs = options.delayMs ?? RETHROTTLE_DELAY_MS
    this.#keepFullscreenPainting = options.keepFullscreenPainting === true
  }

  /** Paint demand is on (a turn runs, or settled less than the delay ago). */
  get unthrottled(): boolean {
    return this.#unthrottled
  }

  register(window: ThrottledWindow): void {
    this.#windows.add(window)
    window.on('closed', () => {
      this.#windows.delete(window)
      this.#armIfIdle()
    })
    for (const event of ['show', 'hide', 'minimize', 'restore'] as const)
      window.on(event, () => this.#apply(window))
    if (this.#keepFullscreenPainting) {
      window.on('enter-full-screen', () => {
        this.#cancel()
        if (!this.#unthrottled) {
          this.#unthrottled = true
          this.#applyAll()
        }
      })
      window.on('leave-full-screen', () => this.#armIfIdle())
    }
    this.#apply(window)
  }

  /** Whether any turn runs in any window (the merged `app.activeWork`). */
  update(busy: boolean): void {
    this.#busy = busy
    if (busy) {
      this.#cancel()
      if (!this.#unthrottled) {
        this.#unthrottled = true
        this.#applyAll()
      }
      return
    }
    this.#armIfIdle()
  }

  /** Speech reads the reply as it streams: that window keeps its cadence even when hidden. */
  setVoiceActive(window: ThrottledWindow, active: boolean): void {
    if (!this.#windows.has(window) || this.#voice.has(window) === active) return
    if (active) this.#voice.add(window)
    else this.#voice.delete(window)
    this.#apply(window)
  }

  #cancel(): void {
    this.#cancelTrailing?.()
    this.#cancelTrailing = null
  }

  #anyFullscreen(): boolean {
    if (!this.#keepFullscreenPainting) return false
    for (const window of this.#windows) {
      try {
        if (!window.isDestroyed() && window.isFullScreen()) return true
      } catch {
        // A window mid-teardown can throw from a geometry query: it is leaving the set.
      }
    }
    return false
  }

  #armIfIdle(): void {
    if (this.#busy || this.#anyFullscreen() || !this.#unthrottled || this.#cancelTrailing !== null) return
    this.#cancelTrailing = this.#timers.setTimeout(() => {
      this.#cancelTrailing = null
      this.#unthrottled = false
      this.#applyAll()
    }, this.#delayMs)
  }

  #applyAll(): void {
    for (const window of this.#windows) this.#apply(window)
  }

  #apply(window: ThrottledWindow): void {
    if (window.isDestroyed()) {
      this.#windows.delete(window)
      return
    }
    const contents = window.webContents
    if (contents.isDestroyed()) return
    try {
      const paints =
        this.#unthrottled && ((window.isVisible() && !window.isMinimized()) || this.#voice.has(window))
      // Only a change is applied: Electron re-shows a hidden page's widget on every call.
      if (contents.getBackgroundThrottling() !== !paints) contents.setBackgroundThrottling(!paints)
    } catch {
      // A window mid-teardown can throw: it is leaving the set.
    }
  }
}
