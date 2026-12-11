/**
 * The app updating itself. Which mechanism a build uses is decided when it is packaged and read
 * from its install stamp; builds that cannot update themselves (a working tree, the Store, a
 * commit build, a Linux package that is not an AppImage) say so with `unsupported`.
 *
 * Checks run on request and every few hours; with background pre-stage on, an available update
 * is downloaded right away so "Update now" only has to restart.
 */

import type { UpdateStatus } from '@hermes/desktop-ipc'

export interface UpdateMechanism {
  check(force: boolean): Promise<UpdateStatus>
  apply(): Promise<UpdateStatus>
  prestage?(): Promise<UpdateStatus>
}

const PERIOD_MS = 4 * 60 * 60 * 1000

export class Updater {
  readonly #onChange: (status: UpdateStatus) => void
  readonly #prestageEnabled: () => boolean
  #mechanism: UpdateMechanism | null = null
  #status: UpdateStatus
  #checking: Promise<UpdateStatus> | null = null
  #timer: ReturnType<typeof setInterval> | null = null

  constructor(reason: string, prestageEnabled: () => boolean, onChange: (status: UpdateStatus) => void) {
    this.#status = { state: 'unsupported', reason }
    this.#prestageEnabled = prestageEnabled
    this.#onChange = onChange
  }

  get status(): UpdateStatus {
    return this.#status
  }

  /** Plugs in the build's mechanism and starts the periodic check. */
  attach(mechanism: UpdateMechanism, current: string): void {
    this.#mechanism = mechanism
    this.#set({ state: 'idle', current, checkedAt: null })
    this.#timer = setInterval(() => void this.check(false), PERIOD_MS)
    this.#timer.unref()
  }

  stop(): void {
    if (this.#timer !== null) clearInterval(this.#timer)
    this.#timer = null
  }

  /** Concurrent checks share one request. */
  check(force: boolean): Promise<UpdateStatus> {
    const mechanism = this.#mechanism
    if (mechanism === null) return Promise.resolve(this.#status)
    if (this.#checking !== null) return this.#checking
    this.#checking = this.#check(mechanism, force).finally(() => {
      this.#checking = null
    })
    return this.#checking
  }

  async apply(): Promise<UpdateStatus> {
    if (this.#mechanism === null) return this.#status
    return this.#set(await this.#mechanism.apply())
  }

  /** For a mechanism reporting progress on its own. */
  report(status: UpdateStatus): void {
    this.#set(status)
  }

  async #check(mechanism: UpdateMechanism, force: boolean): Promise<UpdateStatus> {
    const current = 'current' in this.#status ? this.#status.current : ''
    this.#set({ state: 'checking', current })
    const status = this.#set(await mechanism.check(force))
    if (status.state === 'available' && mechanism.prestage !== undefined && this.#prestageEnabled()) {
      void mechanism.prestage().then(next => this.#set(next))
    }
    return status
  }

  #set(status: UpdateStatus): UpdateStatus {
    this.#status = status
    this.#onChange(status)
    return status
  }
}
