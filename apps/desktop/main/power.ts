/**
 * Samples the machine's power and presence and pushes changes (`ipc/features/power.ts`). The idle
 * clock is used only where it counts the user's input in every app (macOS, Windows): under X11
 * the app's own keep-awake resets it, and Wayland hides it.
 */

import type { PowerMonitor } from 'electron'
import type { HandlersOf, PowerState } from '@hermes/desktop-ipc'
import type { powerChannels } from '../ipc/features/power.ts'

const POLL_MS = 15_000
const IDLE_STEP_S = 60

export class Power {
  readonly #monitor: PowerMonitor
  readonly #clock: boolean
  readonly #onChange: (state: PowerState) => void
  #state: PowerState
  #timer: ReturnType<typeof setInterval> | null = null

  constructor(
    monitor: PowerMonitor,
    platform: NodeJS.Platform,
    onChange: (state: PowerState) => void,
    onResume: () => void,
  ) {
    this.#monitor = monitor
    this.#clock = platform === 'darwin' || platform === 'win32'
    this.#onChange = onChange
    this.#state = { onBattery: false, idleSeconds: null, locked: false, seq: 0 }
    this.#sample()
    const sample = (): void => this.#sample()
    monitor.on('on-battery', sample)
    monitor.on('on-ac', sample)
    monitor.on('lock-screen', sample)
    monitor.on('unlock-screen', sample)
    monitor.on('resume', onResume)
    monitor.on('unlock-screen', onResume)
    this.#timer = setInterval(() => this.#sample(), POLL_MS)
    this.#timer.unref()
  }

  get state(): PowerState {
    return this.#state
  }

  stop(): void {
    if (this.#timer !== null) clearInterval(this.#timer)
    this.#timer = null
  }

  #sample(): void {
    const idle = this.#clock ? this.#monitor.getSystemIdleTime() : null
    const next = {
      onBattery: this.#monitor.isOnBatteryPower(),
      // Pushed at minute steps: a second-by-second idle count is noise to the renderer.
      idleSeconds: idle === null ? null : Math.floor(idle / IDLE_STEP_S) * IDLE_STEP_S,
      locked: this.#clock && this.#monitor.getSystemIdleState(IDLE_STEP_S) === 'locked',
    }
    const before = this.#state
    if (
      next.onBattery === before.onBattery &&
      next.idleSeconds === before.idleSeconds &&
      next.locked === before.locked &&
      before.seq > 0
    )
      return
    this.#state = { ...next, seq: before.seq + 1 }
    this.#onChange(this.#state)
  }
}

const UNKNOWN: PowerState = { onBattery: false, idleSeconds: null, locked: false, seq: 0 }

/** `power` is null until the app is ready (Electron's powerMonitor exists only then). */
export function powerHandlers(
  power: () => Power | null,
  offered: () => void,
): HandlersOf<typeof powerChannels> {
  return { 'power.state': () => power()?.state ?? UNKNOWN, 'power.keepAwakeOffered': () => offered() }
}
