/** One `ProfileBackend` per profile, created on first use; the primary profile's status is pushed. */

import type { BackendStatus, ProfileId } from '@hermes/desktop-ipc'
import { ProfileBackend } from './backend.ts'
import type { BackendDeps } from './backend.ts'

export class Backends {
  readonly primary: ProfileId
  readonly #deps: Omit<BackendDeps, 'onStatus'>
  readonly #onPrimaryStatus: (status: BackendStatus) => void
  readonly #byProfile = new Map<ProfileId, ProfileBackend>()

  constructor(
    primary: ProfileId,
    deps: Omit<BackendDeps, 'onStatus'>,
    onPrimaryStatus: (status: BackendStatus) => void,
  ) {
    this.primary = primary
    this.#deps = deps
    this.#onPrimaryStatus = onPrimaryStatus
  }

  get(profile: ProfileId): ProfileBackend {
    let backend = this.#byProfile.get(profile)
    if (backend === undefined) {
      const onStatus = profile === this.primary ? this.#onPrimaryStatus : () => undefined
      backend = new ProfileBackend(profile, { ...this.#deps, onStatus })
      this.#byProfile.set(profile, backend)
    }
    return backend
  }
}
