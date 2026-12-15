/**
 * Loopback reach for the in-app browser against an SSH backend (main's `electron/preview-reach.ts`,
 * 0600738f6d). The browser pane renders on this machine; the agent runs on the host. An agent's
 * "your dev server is at http://localhost:5173" is true there and means nothing here (or someone
 * else's service), so the pane asks for a forward over the SSH connection it already holds and
 * loads `http://127.0.0.1:<local port>` with the same path, query and hash.
 *
 * Only SSH can do this: a URL or cloud backend is an HTTP endpoint with no tunnel to borrow. Those
 * keep the address unchanged and the pane explains why it does not load (`preview.web.remoteLoopback`).
 *
 * The security boundary is the transport (only a host the user is already signed in to is ever
 * reached), not a list of ports: any port a dev server picked is accepted.
 */

import { loopbackTarget } from '@hermes/desktop-ipc'

/** A forward is a live socket into another machine: it should not outlive the person's attention.
 * Each reuse inside the lease keeps the same port; an expired lease is replaced. */
export const REACH_LEASE_MS = 15 * 60 * 1000

/** `rawUrl` addressed to this machine's end of a forward; path, query and hash kept. Always http:
 * the forward carries plain TCP to a dev server that almost never terminates TLS. */
export function rewriteToLocalPort(rawUrl: string, localPort: number): string {
  const parsed = new URL(rawUrl)
  parsed.hostname = '127.0.0.1'
  parsed.port = String(localPort)
  parsed.protocol = 'http:'
  return parsed.toString()
}

/** One open forward: this machine's port, and how to stop it. */
export interface ReachForward {
  readonly localPort: number
  readonly close: () => void
}

interface Lease {
  readonly forward: Promise<ReachForward | null>
  readonly expiresAt: number
  readonly timer: ReturnType<typeof setTimeout>
}

/**
 * The forwards one connection has open for the browser, one per remote port (navigating around a
 * dev server is the same tunnel; a forward per page would leak one per click).
 */
export class LoopbackLeases {
  readonly #open: (remotePort: number) => Promise<ReachForward | null>
  readonly #now: () => number
  readonly #leases = new Map<number, Lease>()
  /** The local ports of the forwards open now. */
  readonly #locals = new Set<number>()

  /** `open` forwards a remote port and resolves once it listens; null when the connection is gone.
   * A failed forward rejects: the caller decides whether a dead tunnel is worth saying. */
  constructor(open: (remotePort: number) => Promise<ReachForward | null>, now: () => number = Date.now) {
    this.#open = open
    this.#now = now
  }

  /** `rawUrl` through a live lease for its port (opened if needed); null when it is not loopback
   * or the connection could not give a forward. */
  async resolve(rawUrl: string): Promise<string | null> {
    const target = loopbackTarget(rawUrl)
    if (target === null) return null
    // Already this machine's end of one of these forwards (the page's own address after a forwarded
    // load, reloaded or popped out): it loads as it is, never forwarded to that port on the host.
    if (this.#locals.has(target.port)) return null
    let lease = this.#leases.get(target.port)
    if (lease !== undefined && lease.expiresAt <= this.#now()) {
      this.#drop(target.port, lease)
      lease = undefined
    }
    if (lease === undefined) {
      const forward = this.#open(target.port)
      const timer = setTimeout(() => this.#drop(target.port, made), REACH_LEASE_MS)
      // A lease timer never holds the app open at quit.
      timer.unref?.()
      const made: Lease = { forward, expiresAt: this.#now() + REACH_LEASE_MS, timer }
      lease = made
      this.#leases.set(target.port, made)
      // A forward that failed or found no connection is not kept: the next page asks again.
      void forward.then(
        opened => opened === null && this.#drop(target.port, made),
        () => this.#drop(target.port, made),
      )
    }
    const opened = await lease.forward
    if (opened === null) return null
    if (this.#leases.get(target.port) === lease) this.#locals.add(opened.localPort)
    return rewriteToLocalPort(rawUrl, opened.localPort)
  }

  /** Stop every forward: the connection changed or went away. */
  closeAll(): void {
    for (const [port, lease] of this.#leases) this.#drop(port, lease)
  }

  get size(): number {
    return this.#leases.size
  }

  #drop(port: number, lease: Lease): void {
    if (this.#leases.get(port) !== lease) return
    this.#leases.delete(port)
    clearTimeout(lease.timer)
    void lease.forward.then(
      opened => {
        if (opened === null) return undefined
        this.#locals.delete(opened.localPort)
        return opened.close()
      },
      () => undefined,
    )
  }
}
