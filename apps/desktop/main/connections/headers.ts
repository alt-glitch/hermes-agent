/** Access-proxy header values stay in the main process. The renderer can name saved
 * values in an edit but can never read them back. */
import { isObject, type Doc } from '../shared-file.ts'

export type ExtraHeaders = Readonly<Record<string, string>>
export type HeaderEdit = { readonly name: string; readonly value: string }

const MANAGED = new Set([
  'authorization',
  'connection',
  'content-length',
  'content-type',
  'cookie',
  'host',
  'origin',
  'referer',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
  'x-hermes-session-token',
  'range',
  'set-cookie',
])
const validName = (name: string) =>
  /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(name) &&
  !/^(?:sec-|proxy-)/i.test(name) &&
  !MANAGED.has(name.toLowerCase())
const validValue = (value: string) => /^[\x20-\x7e]+$/.test(value)

const stored = (raw: unknown) => Object.entries(isObject(raw) ? raw : {}).filter(([name]) => validName(name))

export const headerNames = (raw: unknown): readonly string[] => stored(raw).map(([name]) => name)

export function extraHeaders(raw: unknown): ExtraHeaders {
  const result = new Map<string, string>()
  for (const [name, secret] of stored(raw)) {
    const value = isObject(secret) ? (secret['encoding'] === 'plain' ? secret['value'] : null) : secret
    if (typeof value === 'string' && validValue(value.trim())) result.set(name, value.trim())
  }
  return Object.fromEntries(result)
}

/** An omitted row is removed, a blank value keeps the envelope of that exact saved header.
 * The caller supplies no prior values after an address change. */
export function editHeaders(raw: unknown, edits: readonly HeaderEdit[]): Doc {
  const existing = new Map(stored(raw).map(([key, value]) => [key.toLowerCase(), value] as const))
  const seen = new Set<string>()
  const result = new Map<string, unknown>()
  for (const edit of edits) {
    const name = edit.name.trim(),
      value = edit.value.trim()
    if (!name && !value) continue
    if (!validName(name)) throw new Error('Enter a valid header name that Hermes does not manage.')
    const key = name.toLowerCase()
    if (seen.has(key)) throw new Error('Use each header name only once.')
    seen.add(key)
    if (!value && existing.has(key)) result.set(name, existing.get(key))
    else if (validValue(value)) result.set(name, { encoding: 'plain', value })
    else throw new Error('Enter a single-line value for every gateway header.')
  }
  return Object.fromEntries(result)
}

/** Chromium's webRequest hook also sees subframes, guest content and unrelated sockets.
 * Only an exact handshake minted for this target can claim the headers, once, briefly. */
export class GatewayHandshakes {
  readonly #issued = new Map<string, { url: string; expires: number; headers: ExtraHeaders }>()

  issue(url: string, token: string, headers: ExtraHeaders): void {
    const now = Date.now()
    for (const [key, entry] of this.#issued) if (entry.expires <= now) this.#issued.delete(key)
    this.#issued.set('hermes.token.' + token, { url, expires: now + 30000, headers })
  }

  take(url: string, requestHeaders: Record<string, string>): ExtraHeaders | undefined {
    const value = Object.entries(requestHeaders).find(
      ([name]) => name.toLowerCase() === 'sec-websocket-protocol',
    )?.[1]
    const protocols = value?.split(',').map(protocol => protocol.trim())
    if (!protocols?.includes('hermes.wire.v1')) return
    const credential = protocols.find(protocol => protocol.startsWith('hermes.token.'))
    if (!credential) return
    const entry = this.#issued.get(credential)
    if (!entry || entry.url !== url || entry.expires <= Date.now()) return
    this.#issued.delete(credential)
    return entry.headers
  }

  clear(): void {
    this.#issued.clear()
  }
}
