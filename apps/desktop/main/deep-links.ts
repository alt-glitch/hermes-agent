/**
 * `hermes://` links. A link arrives from the OS (macOS `open-url`), from a second launch's argv,
 * or from our own argv at a cold start. Until the main window's renderer says it is ready, the
 * latest link waits; then it is delivered once. A link is `{kind: host, name: path, params}`.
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

/** Holds the latest link until the renderer is ready for it. */
export class DeepLinks {
  readonly #deliver: (link: DeepLink) => void
  #pending: DeepLink | null = null
  #ready = false

  constructor(deliver: (link: DeepLink) => void) {
    this.#deliver = deliver
  }

  receive(raw: string): boolean {
    const link = parseDeepLink(raw)
    if (link === null) return false
    if (this.#ready) this.#deliver(link)
    else this.#pending = link
    return true
  }

  ready(): void {
    this.#ready = true
    const pending = this.#pending
    this.#pending = null
    if (pending !== null) this.#deliver(pending)
  }

  /** The main window went away; its replacement must say ready again before links flow. */
  reset(): void {
    this.#ready = false
  }
}
