/**
 * One `ProfileBackend` per profile on the current target, created on first use; the primary
 * profile's status is pushed. When the target changes (another primary connection, an edited
 * address) the backends of the old one are dropped and the primary profile is dialed again.
 */

import type { BackendStatus, ProfileId } from '@hermes/desktop-ipc'
import { DEFAULT_PROFILE } from '@hermes/desktop-ipc'
import { ProfileBackend } from './backend.ts'
import type { Target } from './backend.ts'
import type { Logger } from './log.ts'

export class Backends {
  readonly #localProfile: ProfileId
  readonly #target: () => Target
  readonly #log: Logger
  readonly #onExit: (profile: ProfileId) => void
  readonly #onPrimaryStatus: (status: BackendStatus) => void
  readonly #byProfile = new Map<ProfileId, ProfileBackend>()

  constructor(
    primary: ProfileId,
    deps: {
      readonly target: () => Target
      readonly log: Logger
      readonly onExit: (profile: ProfileId) => void
    },
    onPrimaryStatus: (status: BackendStatus) => void,
  ) {
    this.#localProfile = primary
    this.#target = deps.target
    this.#log = deps.log
    this.#onExit = deps.onExit
    this.#onPrimaryStatus = onPrimaryStatus
  }

  /** The active profile on this computer does not choose a profile on another one. */
  get primary(): ProfileId {
    const target = this.#target()
    return target.kind === 'local' ? this.#localProfile : (target.initialProfile ?? DEFAULT_PROFILE)
  }

  /** Never return a dialer or credentials in window boot facts. */
  windowTarget(expected?: Pick<Target, 'gateway' | 'generation'>) {
    const { gateway, generation } = this.#target()
    if (expected && (expected.gateway !== gateway || expected.generation !== generation))
      throw new Error('The active gateway has changed.')
    return { gateway, generation }
  }

  groupEndpoint(): string {
    const target = this.#target()
    if (!target.groupEndpoint) throw new Error('Group recovery is unavailable on this connection.')
    return target.groupEndpoint
  }

  /** Stops every liveness watch (the app quits). */
  stop(): void {
    for (const backend of this.#byProfile.values()) backend.stop()
  }

  get(profile: ProfileId): ProfileBackend {
    const target = this.#target()
    let backend = this.#byProfile.get(profile)
    if (backend === undefined || backend.targetKey !== target.key) {
      backend?.stop()
      const created: ProfileBackend = new ProfileBackend(profile, {
        target,
        log: this.#log,
        // A backend of a target that was replaced meanwhile no longer speaks for the window.
        onStatus: status => {
          if (profile === this.primary && this.#byProfile.get(profile) === created)
            this.#onPrimaryStatus(status)
        },
        onExit: exited => {
          if (this.#byProfile.get(exited) === created) this.#onExit(exited)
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
      if (backend.targetKey !== key) {
        backend.stop()
        this.#byProfile.delete(profile)
      }
    }
    void this.get(this.primary).retry()
  }
}
