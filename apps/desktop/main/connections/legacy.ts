/**
 * What older desktop builds kept in their user-data dir, read once into the machine's list:
 *
 * - `connections.json`: the v2 registry before it moved to the machine root.
 * - `connection.json`: the v1 shape (a global `mode` + `remote` block and per-profile overrides
 *   in `profiles`); a v2 registry found in it is read as one. Its global route is added to the
 *   list as the primary when the list does not have it (the two files could drift apart).
 * - `native-oauth-tokens.json`: OAuth sign-ins keyed by gateway URL.
 *
 * Secrets the old builds sealed with the OS keychain (`{encoding: 'safeStorage'}`) are opened
 * with `decrypt` and stored plain, as the shared list does; one that will not open stays as it
 * was and is named in a notice. These files are only read, never written: an older build keeps
 * working, and once imported (`importedFrom`) they are never consulted again.
 */

import { join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { Doc } from '../shared-file.ts'
import { isObject, readLoose } from '../shared-file.ts'
import type { ConnectionId, Entry, Registry } from './registry.ts'
import {
  dialIdentity,
  findEntry,
  hostLabel,
  idForLabel,
  LOCAL_ID,
  normalizeUrl,
  parseRegistry,
  parseSsh,
  uniqueLabel,
} from './registry.ts'
import { textOf } from '../json-file.ts'

/** Opens a keychain-sealed secret; '' when it cannot. */
export type Decrypt = (secret: Doc) => string

function openEnvelope(secret: Doc, decrypt: Decrypt): string {
  if (secret['encoding'] === 'plain') return textOf(secret['value'])
  if (secret['encoding'] !== 'safeStorage') return ''
  try {
    return decrypt(secret)
  } catch {
    // OS diagnostics can include private data. Leave the original envelope intact for a retry.
    return ''
  }
}

export interface Notice {
  readonly connectionId: string
  readonly field: string
  readonly reason: string
}

export interface TokenSet {
  readonly accessToken: string
  readonly refreshToken: string
  /** Unix seconds; 0 when unknown. */
  readonly expiresAt: number
  readonly provider: string
  readonly userId: string
}

export interface LegacyTokens {
  /** Sets keyed by the gateway URL that issued them. */
  readonly sets: Readonly<Record<string, TokenSet>>
  /** Envelopes that would not open, kept for a later launch. */
  readonly sealed: Readonly<Record<string, Doc>>
}

const remoteLike = (mode: unknown): mode is 'remote' | 'cloud' => mode === 'remote' || mode === 'cloud'

/** The user-data registry as the old build would have shown it, secrets opened. */
export function readLegacyRegistry(
  userData: string,
  decrypt: Decrypt,
): { registry: Registry; notices: Notice[] } {
  const v1 = readLoose(join(userData, 'connection.json')) ?? {}
  const v2 = readLoose(join(userData, 'connections.json'))
  const base =
    v2 !== null ? parseRegistry(v2) : Array.isArray(v1['connections']) ? parseRegistry(v1) : migrateV1(v1)
  return openSecrets(withV1Route(base, v1), decrypt)
}

/** v1 had no labels: they come from the URL host or SSH host. The global route is the primary. */
export function migrateV1(v1: Doc): Registry {
  let registry = parseRegistry({})
  const add = (block: Doc, kind: 'remote' | 'cloud' | 'ssh'): ConnectionId | null => {
    const entry = v1Entry(registry, block, kind)
    if (entry === null) return null
    const twin = registry.connections.find(c => dialIdentity(c) === dialIdentity(entry))
    if (twin !== undefined) return twin.id
    registry = { ...registry, connections: [...registry.connections, entry] }
    return entry.id
  }
  const remote = isObject(v1['remote']) ? v1['remote'] : {}
  const mode = v1['mode']
  const primary = remoteLike(mode) ? add(remote, mode) : mode === 'ssh' ? add(remote, 'ssh') : null
  const profiles = isObject(v1['profiles']) ? Object.values(v1['profiles']) : []
  for (const block of profiles) {
    // A profile a desktop plugin's launcher serves is a route, not a gateway the user saved.
    if (!isObject(block) || (block['mode'] === 'remote' && isObject(block['launcher']))) continue
    if (remoteLike(block['mode'])) add(block, block['mode'])
    else if (block['mode'] === 'ssh') add(block, 'ssh')
    else if (block['mode'] === 'local' && isObject(block['savedSsh'])) add(block['savedSsh'], 'ssh')
  }
  return primary === null ? registry : { ...registry, primary, lastUsed: primary }
}

function v1Entry(registry: Registry, block: Doc, kind: 'remote' | 'cloud' | 'ssh'): Entry | null {
  const labels = registry.connections.map(c => c.label)
  const ids = registry.connections.map(c => c.id)
  if (kind === 'ssh') {
    const ssh = parseSsh(block)
    if (ssh === null) return null
    const label = uniqueLabel(ssh.host, labels)
    return { kind, id: idForLabel(label, ids), label, rest: {}, ssh }
  }
  const url = typeof block['url'] === 'string' ? block['url'].trim() : ''
  if (url === '') return null
  const label = uniqueLabel(hostLabel(url) ?? (kind === 'cloud' ? 'Hermes Cloud' : 'Remote gateway'), labels)
  const token = isObject(block['token']) ? block['token'] : null
  const rest = new Map<string, unknown>()
  if (isObject(block['headers'])) rest.set('headers', block['headers'])
  for (const field of kind === 'cloud' ? ['name', 'org'] : []) {
    if (typeof block[field] === 'string' && block[field] !== '') rest.set(field, block[field])
  }
  const authMode = block['authMode'] === 'oauth' || (kind === 'cloud' && token === null) ? 'oauth' : 'token'
  return { kind, id: idForLabel(label, ids), label, rest: Object.fromEntries(rest), url, authMode, token }
}

/** The v1 global route, when the registry does not have it, added and made primary. */
function withV1Route(registry: Registry, v1: Doc): Registry {
  const mode = v1['mode']
  if (!remoteLike(mode) && mode !== 'ssh') return registry
  const block = isObject(v1['remote']) ? v1['remote'] : {}
  if (remoteLike(mode)) {
    try {
      const url = normalizeUrl(typeof block['url'] === 'string' ? block['url'] : '')
      if (registry.connections.some(c => (c.kind === 'remote' || c.kind === 'cloud') && sameUrl(c.url, url)))
        return registry
    } catch {
      return registry
    }
  }
  const entry = v1Entry(registry, block, mode === 'ssh' ? 'ssh' : mode)
  if (entry === null) return registry
  const twin = registry.connections.find(c => dialIdentity(c) === dialIdentity(entry))
  if (twin !== undefined) return registry
  return { ...registry, connections: [...registry.connections, entry], primary: entry.id, lastUsed: entry.id }
}

const sameUrl = (a: string, b: string): boolean => {
  try {
    return normalizeUrl(a) === normalizeUrl(b)
  } catch {
    return false
  }
}

/** Every sealed token or header opened with `decrypt`; one that will not open stays sealed. */
export function openSecrets(registry: Registry, decrypt: Decrypt): { registry: Registry; notices: Notice[] } {
  const notices: Notice[] = []
  const openDoc = (secret: Doc, id: string, field: string): Doc => {
    if (secret['encoding'] === 'plain') return secret
    const value = openEnvelope(secret, decrypt)
    if (value !== '') return { encoding: 'plain', value }
    notices.push({ connectionId: id, field, reason: 'undecryptable' })
    return secret
  }
  const open = (secret: unknown, id: string, field: string): unknown =>
    isObject(secret) ? openDoc(secret, id, field) : secret
  const openMap = (map: unknown, id: string, field: string): unknown =>
    isObject(map)
      ? Object.fromEntries(
          Object.entries(map).map(([name, secret]) => [name, open(secret, id, `${field}.${name}`)]),
        )
      : map
  const connections = registry.connections.map((entry): Entry => {
    const opened = new Map(Object.entries(entry.rest))
    for (const field of ['headers', 'ownerTokens']) {
      const value = opened.get(field)
      if (value !== undefined) opened.set(field, openMap(value, entry.id, field))
    }
    const token = opened.get('token')
    if (entry.kind === 'ssh' && token !== undefined) opened.set('token', open(token, entry.id, 'token'))
    const rest = Object.fromEntries(opened)
    if (entry.kind === 'remote' || entry.kind === 'cloud') {
      return { ...entry, rest, token: entry.token === null ? null : openDoc(entry.token, entry.id, 'token') }
    }
    return { ...entry, rest }
  })
  // Quarantined entries are the user's data too: their secrets get the same treatment.
  const quarantined = registry.quarantined.map((item, index) => {
    const entry = item['entry']
    if (!isObject(entry)) return item
    const id = `quarantined.${index}`
    const opened = new Map(Object.entries(entry))
    if (entry['token'] !== undefined) opened.set('token', open(entry['token'], id, 'token'))
    for (const field of ['headers', 'ownerTokens']) {
      if (entry[field] !== undefined) opened.set(field, openMap(entry[field], id, field))
    }
    return { ...item, entry: Object.fromEntries(opened) }
  })
  return { registry: { ...registry, connections, quarantined }, notices }
}

/** `native-oauth-tokens.json`: each URL's envelope opened once. */
export function readLegacyTokens(userData: string, decrypt: Decrypt): LegacyTokens {
  const doc = readLoose(join(userData, 'native-oauth-tokens.json')) ?? {}
  const sets: Record<string, TokenSet> = {}
  const sealed: Record<string, Doc> = {}
  for (const [url, envelope] of Object.entries(doc)) {
    if (!isObject(envelope)) continue
    const set = openSignIn(envelope, decrypt)
    if (set === null) sealed[url] = envelope
    else sets[url] = set
  }
  return { sets, sealed }
}

export function openSignIn(envelope: Doc, decrypt: Decrypt): TokenSet | null {
  return parseTokenSet(safeJson(openEnvelope(envelope, decrypt)))
}

const safeJson = (text: string): unknown => {
  const parsed = s.parseJsonText(s.unknown, text)
  return parsed.ok ? parsed.value : null
}

/** A stored token set (camelCase), or null when it has no access token. */
export function parseTokenSet(raw: unknown): TokenSet | null {
  if (!isObject(raw) || typeof raw['accessToken'] !== 'string' || raw['accessToken'] === '') return null
  const expiresAt = Number(raw['expiresAt'])
  return {
    accessToken: raw['accessToken'],
    refreshToken: typeof raw['refreshToken'] === 'string' ? raw['refreshToken'] : '',
    expiresAt: Number.isFinite(expiresAt) ? expiresAt : 0,
    provider: typeof raw['provider'] === 'string' ? raw['provider'] : '',
    userId: typeof raw['userId'] === 'string' ? raw['userId'] : '',
  }
}

/**
 * Merges the user-data list into the machine's list without losing either: an entry with the
 * same dial identity (URL, SSH target) is the same connection, the machine's copy wins and
 * gains secrets it lacked; anything else is added under a free id and label. This device's
 * label, the primary and the last-used entry come from the user-data list where the machine's
 * list still holds the defaults.
 */
export function mergeRegistries(store: Registry, incoming: Registry): Registry {
  let connections = [...store.connections]
  const idMap = new Map<string, ConnectionId>([[LOCAL_ID, LOCAL_ID]])
  for (const entry of incoming.connections) {
    if (entry.kind === 'local') {
      const local = findEntry({ ...store, connections }, LOCAL_ID)
      if (local !== undefined && local.label === 'This device' && entry.label !== local.label) {
        const label = uniqueLabel(
          entry.label,
          connections.filter(c => c.id !== LOCAL_ID).map(c => c.label),
        )
        connections = connections.map(c => (c.id === LOCAL_ID ? { ...c, label } : c))
      }
      continue
    }
    const identity = dialIdentity(entry)
    const same =
      connections.find(c => c.id === entry.id && dialIdentity(c) === identity) ??
      connections.find(c => identity !== null && dialIdentity(c) === identity)
    if (same !== undefined) {
      connections = connections.map(c => (c === same ? fillSecrets(c, entry) : c))
      idMap.set(entry.id, same.id)
      continue
    }
    const label = uniqueLabel(
      entry.label,
      connections.map(c => c.label),
    )
    const taken = connections.map(c => c.id)
    const id = taken.includes(entry.id) ? idForLabel(label, taken) : entry.id
    connections.push({ ...entry, id, label })
    idMap.set(entry.id, id)
  }
  const mapped = (id: string): ConnectionId => idMap.get(id) ?? LOCAL_ID
  const primary = store.primary === LOCAL_ID ? mapped(incoming.primary) : store.primary
  const rest =
    store.rest['launchMode'] === 'last-used'
      ? store.rest
      : {
          ...store.rest,
          ...(incoming.rest['launchMode'] === undefined ? {} : { launchMode: incoming.rest['launchMode'] }),
        }
  return {
    primary,
    lastUsed: store.lastUsed === store.primary ? mapped(incoming.lastUsed) : store.lastUsed,
    connections,
    quarantined: [...store.quarantined, ...incoming.quarantined].slice(0, 20),
    rest,
  }
}

function fillSecrets(target: Entry, source: Entry): Entry {
  const headers = isObject(source.rest['headers'])
    ? { ...source.rest['headers'], ...(isObject(target.rest['headers']) ? target.rest['headers'] : {}) }
    : target.rest['headers']
  const rest = headers === undefined ? target.rest : { ...target.rest, headers }
  if (
    (target.kind === 'remote' || target.kind === 'cloud') &&
    (source.kind === 'remote' || source.kind === 'cloud')
  )
    return { ...target, rest, token: target.token ?? source.token }
  return { ...target, rest }
}
