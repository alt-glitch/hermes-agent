/**
 * `hermes://` links. A link arrives from the OS (macOS `open-url`), from a second launch's argv,
 * or from our own argv at a cold start. Until the main window's renderer says it is ready, the
 * latest link waits; then it is delivered once. A link is `{kind: host, name: path, params}`.
 *
 * `hermes://launch` brings the app up and does nothing else (main cb99aaa173): it is handled here,
 * never queued or delivered, and nothing after `launch` is read, so it cannot navigate or prefill.
 * It is recognized on the raw URL before any decoding, so a malformed tail cannot stop it
 * (81b193e757).
 */

import type { DeepLink } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import { DEEP_LINK_SCHEMES } from './startup.ts'

const MAX_LINK_LENGTH = 8192

export function parseDeepLink(raw: string): DeepLink | null {
  if (raw.length > MAX_LINK_LENGTH) return null
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  const scheme = url.protocol.replace(/:$/, '').toLowerCase()
  if (!s.isOneOf(DEEP_LINK_SCHEMES, scheme)) return null
  const kind = url.hostname.toLowerCase()
  if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(kind) || url.username || url.password || url.port) return null
  if (new Set(url.searchParams.keys()).size !== url.searchParams.size) return null
  try {
    const name = decodeURIComponent(url.pathname.replace(/^\/+/, '').replace(/\/+$/, ''))
    return { kind, name, params: Object.fromEntries(url.searchParams) }
  } catch {
    // A malformed percent escape in a second launch must leave the running window intact.
    return null
  }
}

/** `hermes://launch`, whatever follows it. */
export function isLaunchLink(raw: string): boolean {
  if (raw.length > MAX_LINK_LENGTH) return false
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    return false
  }
  return (
    s.isOneOf(DEEP_LINK_SCHEMES, url.protocol.replace(/:$/, '').toLowerCase()) && url.hostname === 'launch'
  )
}

/**
 * Holds the latest link until the renderer is ready for it, and a request to open the update
 * panel (an update notice answered at start, before the page listens: main _pendingOpenUpdates).
 */
export class DeepLinks {
  readonly #deliver: (link: DeepLink) => void
  readonly #launch: () => void
  readonly #openUpdates: () => void
  #pending: DeepLink | null = null
  #updatesPending = false
  #ready = false

  /** `launch` brings the app up for `hermes://launch` (a window still booting keeps its own reveal). */
  constructor(
    deliver: (link: DeepLink) => void,
    launch: () => void = () => undefined,
    openUpdates: () => void = () => undefined,
  ) {
    this.#deliver = deliver
    this.#launch = launch
    this.#openUpdates = openUpdates
  }

  /** Opens the update panel now, or once the main window's page says it is ready. */
  openUpdates(): void {
    if (this.#ready) this.#openUpdates()
    else this.#updatesPending = true
  }

  receive(raw: string): boolean {
    if (isLaunchLink(raw)) {
      this.#launch()
      return true
    }
    const link = parseDeepLink(raw)
    if (link === null) return false
    if (this.#ready) this.#deliver(link)
    else this.#pending = link
    return true
  }

  ready(): void {
    this.#ready = true
    if (this.#updatesPending) {
      this.#updatesPending = false
      this.#openUpdates()
    }
    const pending = this.#pending
    this.#pending = null
    if (pending !== null) this.#deliver(pending)
  }

  /** The main window went away; its replacement must say ready again before links flow. */
  reset(): void {
    this.#ready = false
  }
}
