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
  #staging: Promise<UpdateStatus> | null = null
  #applying: Promise<UpdateStatus> | null = null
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
    if (this.#staging !== null || this.#applying !== null) return Promise.resolve(this.#status)
    this.#checking = this.#check(mechanism, force).finally(() => {
      this.#checking = null
    })
    return this.#checking
  }

  apply(): Promise<UpdateStatus> {
    if (this.#applying) return this.#applying
    const mechanism = this.#mechanism
    if (!mechanism) return Promise.resolve(this.#status)
    this.#applying = this.#apply(mechanism).finally(() => {
      this.#applying = null
    })
    return this.#applying
  }

  async #apply(mechanism: UpdateMechanism): Promise<UpdateStatus> {
    if (this.#checking) await this.#checking
    const stage = this.#staging
    if (stage && (await stage).state !== 'ready') return this.#status
    try {
      return this.#set(await mechanism.apply())
    } catch (error) {
      return this.#failure('apply-failed', error)
    }
  }

  /** For a mechanism reporting progress on its own. */
  report(status: UpdateStatus): void {
    this.#set(status)
  }

  async #check(mechanism: UpdateMechanism, force: boolean): Promise<UpdateStatus> {
    const current = 'current' in this.#status ? this.#status.current : ''
    this.#set({ state: 'checking', current })
    const status = await mechanism.check(force).then(
      state => this.#set(state),
      error => this.#failure('check-failed', error),
    )
    if (status.state === 'available' && mechanism.prestage !== undefined && this.#prestageEnabled()) {
      this.#set({ state: 'downloading', current, next: status.next, percent: 0 })
      this.#staging = mechanism
        .prestage()
        .then(
          next => this.#set(next),
          error => this.#failure('apply-failed', error),
        )
        .finally(() => {
          this.#staging = null
        })
    }
    return status
  }

  #failure(code: 'check-failed' | 'apply-failed', error: unknown): UpdateStatus {
    const current = 'current' in this.#status ? this.#status.current : ''
    return this.#set({ state: 'failed', current, code, message: String(error) })
  }

  #set(status: UpdateStatus): UpdateStatus {
    this.#status = status
    this.#onChange(status)
    return status
  }
}
