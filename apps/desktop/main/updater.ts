/**
 * The app updating itself. Builds that cannot update themselves (a working tree, a Store build,
 * a commit build) say so with `unsupported`; the packaged mechanisms plug in behind `check` and
 * `apply` (slice 6 of the plan).
 */

import type { UpdateStatus } from '@hermes/desktop-ipc'

export interface UpdateMechanism {
  check(force: boolean): Promise<UpdateStatus>
  apply(): Promise<UpdateStatus>
}

export class Updater {
  readonly #mechanism: UpdateMechanism | null
  readonly #onChange: (status: UpdateStatus) => void
  #status: UpdateStatus

  constructor(
    mechanism: UpdateMechanism | null,
    current: string,
    reason: string,
    onChange: (status: UpdateStatus) => void,
  ) {
    this.#mechanism = mechanism
    this.#onChange = onChange
    this.#status =
      mechanism === null ? { state: 'unsupported', reason } : { state: 'idle', current, checkedAt: null }
  }

  get status(): UpdateStatus {
    return this.#status
  }

  async check(force: boolean): Promise<UpdateStatus> {
    if (this.#mechanism === null) return this.#status
    return this.#set(await this.#mechanism.check(force))
  }

  async apply(): Promise<UpdateStatus> {
    if (this.#mechanism === null) return this.#status
    return this.#set(await this.#mechanism.apply())
  }

  #set(status: UpdateStatus): UpdateStatus {
    this.#status = status
    this.#onChange(status)
    return status
  }
}
