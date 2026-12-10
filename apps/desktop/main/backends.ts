/**
 * One `ProfileBackend` per profile on the current target, created on first use; the primary
 * profile's status is pushed. When the target changes (another primary connection, an edited
 * address) the backends of the old one are dropped and the primary profile is dialed again.
 */

import type { BackendStatus, ProfileId } from '@hermes/desktop-ipc'
import { ProfileBackend } from './backend.ts'
import type { Target } from './backend.ts'
import type { Logger } from './log.ts'

export class Backends {
  readonly primary: ProfileId
  readonly #target: () => Target
  readonly #log: Logger
  readonly #onPrimaryStatus: (status: BackendStatus) => void
  readonly #byProfile = new Map<ProfileId, ProfileBackend>()

  constructor(
    primary: ProfileId,
    deps: { readonly target: () => Target; readonly log: Logger },
    onPrimaryStatus: (status: BackendStatus) => void,
  ) {
    this.primary = primary
    this.#target = deps.target
    this.#log = deps.log
    this.#onPrimaryStatus = onPrimaryStatus
  }

  get(profile: ProfileId): ProfileBackend {
    const target = this.#target()
    let backend = this.#byProfile.get(profile)
    if (backend === undefined || backend.targetKey !== target.key) {
      const created: ProfileBackend = new ProfileBackend(profile, {
        target,
        log: this.#log,
        // A backend of a target that was replaced meanwhile no longer speaks for the window.
        onStatus: status => {
          if (profile === this.primary && this.#byProfile.get(profile) === created)
            this.#onPrimaryStatus(status)
        },
      })
      backend = created
      this.#byProfile.set(profile, backend)
    }
    return backend
  }

  /**
   * The target may have changed, or a sign-in may have fixed what failed: dial the primary
   * profile again on whatever the target is now.
   */
  retarget(): void {
    const key = this.#target().key
    for (const [profile, backend] of this.#byProfile) {
      if (backend.targetKey !== key) this.#byProfile.delete(profile)
    }
    void this.get(this.primary).retry()
  }
}
