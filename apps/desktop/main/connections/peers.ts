/**
 * Backends on saved connections other than the one this launch's windows dial: Bot Mode's relay carries
 * messages between agents on different machines, so it needs a socket to each of them at once (main's
 * `host.requestProfile` on a registry route, electron/plugin-profile-routes.ts). A peer never pushes a
 * status to the windows and never raises the "backend stopped" toast: those speak for the active
 * connection only. This computer's own gateway is reached only as the active connection, so relaying
 * never starts a local gateway (main #93594: the non-primary local source of a remote-primary Desktop
 * is not a relay route).
 */

import type { ConnectResult, ProfileId } from '@hermes/desktop-ipc'
import { ProfileBackend, type Target } from '../backend.ts'
import type { Logger } from '../log.ts'

/** Where a saved connection's backends live, or why it cannot be a peer (not saved, or this computer's own). */
export type PeerTarget = { readonly target: Target } | { readonly refused: string }

export class PeerBackends {
  readonly #target: (id: string) => PeerTarget
  readonly #log: Logger
  readonly #byKey = new Map<string, ProfileBackend>()

  constructor(target: (id: string) => PeerTarget, log: Logger) {
    this.#target = target
    this.#log = log
  }

  /** Dial `profile` on saved connection `id`; concurrent callers share one attempt, as `backend.connect`. */
  connect(id: string, profile: ProfileId): Promise<ConnectResult> {
    const found = this.#target(id)
    if ('refused' in found)
      return Promise.resolve({
        ok: false,
        failure: { kind: 'start-failed', message: found.refused, retryable: false },
      })
    const resolved = found.target
    const key = `${id}\0${profile}`
    let backend = this.#byKey.get(key)
    if (backend === undefined || backend.targetKey !== resolved.key) {
      backend?.stop()
      backend = new ProfileBackend(profile, {
        target: resolved,
        log: this.#log,
        onStatus: () => undefined,
        onExit: () => undefined,
        // No /health probe every 5 s per peer for the app's life (main #118856's idle cost; it can keep a cloud
        // machine awake): the relay's socket closing is how a dead peer shows, and it redials at its next use.
        probe: false,
      })
      this.#byKey.set(key, backend)
    }
    // A peer that failed before is dialed again: the relay asks once per tick, never in a loop.
    return backend.retry()
  }

  /** Forget the backends of connections no longer saved (or all of them, when the app quits). */
  keep(ids: ReadonlySet<string>): void {
    for (const [key, backend] of this.#byKey) {
      if (ids.has(key.slice(0, key.indexOf('\0')))) continue
      backend.stop()
      this.#byKey.delete(key)
    }
  }
}
