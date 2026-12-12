/**
 * The saved-connections list (the v2 registry the machine's `gateway-connections.json` holds) as
 * a typed value, and every change to it as a pure function.
 *
 * The rules hold by construction: `parseRegistry` always yields exactly one `local` entry, labels
 * unique case-insensitively, and a `primary` (and `lastUsed`) naming an entry; every operation
 * keeps them. Fields this build does not model stay on the entry (`rest`) and on the document, so
 * the Python writer's and newer builds' data survives a write. An entry that cannot be used is
 * kept verbatim in `quarantined`, never dropped.
 */

import { editHeaders, type HeaderEdit } from './headers.ts'
import { isProfileId } from '@hermes/desktop-ipc'
import type { Doc } from '../shared-file.ts'
import { isObject } from '../shared-file.ts'
import { textOf } from '../json-file.ts'

export type ConnectionId = string & { readonly __brand: 'ConnectionId' }
/** A guard that checks: any non-empty string can name a connection (the Python writer's ids included). */
export const isConnectionId = (value: string): value is ConnectionId => value !== ''
function connectionId(value: string): ConnectionId {
  if (isConnectionId(value)) return value
  throw new Error(`not a connection id: ${JSON.stringify(value)}`)
}
export const LOCAL_ID = connectionId('local')
const DEFAULT_LOCAL_LABEL = 'This device'
const LABEL_MAX = 64
const QUARANTINE_CAP = 20

export interface SshTarget {
  readonly host: string
  readonly user: string | null
  /** null is the default port, 22. */
  readonly port: number | null
  readonly keyPath: string | null
  readonly remoteHermesPath: string | null
  readonly remoteProfile: string | null
}

interface Common {
  readonly id: ConnectionId
  readonly label: string
  /** Fields this build does not model (headers, cloud machine ids, old SSH reuse tokens…), as read. */
  readonly rest: Doc
}

export type Entry =
  | (Common & { readonly kind: 'local' })
  | (Common & {
      readonly kind: 'remote' | 'cloud'
      readonly url: string
      readonly authMode: 'token' | 'oauth'
      /** The stored token envelope (`{encoding, value}`), opaque here; null when none. */
      readonly token: Doc | null
    })
  | (Common & { readonly kind: 'ssh'; readonly ssh: SshTarget })

export type UrlEntry = Extract<Entry, { kind: 'remote' | 'cloud' }>
export type SshEntry = Extract<Entry, { kind: 'ssh' }>

export interface Registry {
  readonly primary: ConnectionId
  readonly lastUsed: ConnectionId
  readonly connections: readonly Entry[]
  readonly quarantined: readonly Doc[]
  /** Document fields this build does not model (`launchMode`, `disconnectedCloudMachines`…). */
  readonly rest: Doc
}

/** A change the user asked for that breaks a rule; the message is for them. */
export class Refusal extends Error {}

const MODELED_ENTRY = new Set([
  'id',
  'kind',
  'label',
  'url',
  'authMode',
  'token',
  'host',
  'user',
  'port',
  'keyPath',
  'remoteHermesPath',
  'remoteProfile',
])
const MODELED_DOC = new Set(['version', 'primary', 'lastUsed', 'connections', 'quarantined'])

const str = (value: unknown): string => (typeof value === 'string' ? value.trim() : '')
const listOf = (value: unknown): readonly unknown[] => (Array.isArray(value) ? value : [])
const omit = (doc: Doc, keys: ReadonlySet<string>): Doc =>
  Object.fromEntries(Object.entries(doc).filter(([key]) => !keys.has(key)))

// ── labels and ids ──────────────────────────────────────────────────────────

export const labelKey = (label: string): string => label.trim().toLowerCase()

/** `candidate`, or `candidate 2`, `candidate 3`… when a label of that name is taken. */
export function uniqueLabel(candidate: string, taken: Iterable<string>): string {
  const used = new Set([...taken].map(labelKey))
  const base = candidate.trim().slice(0, LABEL_MAX - 4)
  if (!used.has(labelKey(base))) return base
  for (let n = 2; ; n += 1) if (!used.has(labelKey(`${base} ${n}`))) return `${base} ${n}`
}

/** A new id from a label: its slug, suffixed until free; never `local`. */
export function idForLabel(label: string, taken: Iterable<string>): ConnectionId {
  const used = new Set(taken)
  used.add(LOCAL_ID)
  const slug =
    label
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 48) || 'connection'
  if (!used.has(slug)) return connectionId(slug)
  for (let n = 2; ; n += 1) if (!used.has(`${slug}-${n}`)) return connectionId(`${slug}-${n}`)
}

// ── addresses ───────────────────────────────────────────────────────────────

/** A gateway base URL as stored: http(s), no query, hash or trailing slash. Throws a `Refusal`. */
export function normalizeUrl(raw: string): string {
  let value = raw.trim()
  if (value === '') throw new Refusal('Remote gateway URL is required.')
  // A pasted "host:port" has no scheme; only a real `scheme://` opts out of http.
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(value)) value = `http://${value}`
  let url: URL
  try {
    url = new URL(value)
  } catch {
    throw new Refusal('Remote gateway URL is not valid.')
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:')
    throw new Refusal(`Remote gateway URL must be http:// or https://, got ${url.protocol}`)
  if (url.username || url.password) throw new Refusal('Enter a gateway URL without embedded credentials.')
  url.hash = ''
  url.search = ''
  url.pathname = url.pathname.replace(/\/+$/, '')
  return url.toString().replace(/\/+$/, '')
}

const urlKey = (url: string): string => url.trim().replace(/\/+$/, '').toLowerCase()

/** `host[:port]` of a URL, the label v1 entries get. */
export function hostLabel(url: string): string | null {
  try {
    const { hostname, port } = new URL(url)
    if (hostname === '') return null
    return port !== '' && port !== '80' && port !== '443' ? `${hostname}:${port}` : hostname
  } catch {
    return null
  }
}

/** An SSH target from the old shapes: `ssh user@host:port` in `host`, or explicit fields. */
export function parseSsh(raw: Doc): SshTarget | null {
  let host = str(raw['host']).replace(/^ssh\s+/i, '')
  let user: string | null = null
  let port: number | null = null
  const at = host.indexOf('@')
  if (at > 0) {
    user = host.slice(0, at)
    host = host.slice(at + 1)
  }
  const bracketed = /^\[([^\]]+)\](?::(\d+))?$/.exec(host)
  if (bracketed !== null) {
    host = bracketed[1] ?? ''
    if (bracketed[2] !== undefined) port = Number(bracketed[2])
  } else if ((host.match(/:/g) ?? []).length === 1) {
    const [name = '', rawPort = ''] = host.split(':')
    if (/^\d+$/.test(rawPort)) {
      host = name
      port = Number(rawPort)
    }
  }
  if (host === '' || host.startsWith('-') || /\s/.test(host)) return null
  const explicitPort = textOf(raw['port']).trim()
  if (/^\d+$/.test(explicitPort)) port = Number(explicitPort)
  const profile = str(raw['remoteProfile'])
  return {
    host,
    user: str(raw['user']) || user,
    port: port !== null && Number.isInteger(port) && port > 0 && port <= 65_535 && port !== 22 ? port : null,
    keyPath: str(raw['keyPath']) || null,
    remoteHermesPath: str(raw['remoteHermesPath']) || null,
    remoteProfile: /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(profile) ? profile : null,
  }
}

const sshKey = (t: SshTarget): string =>
  `${(t.user ?? '').toLowerCase()}@${t.host.toLowerCase()}:${t.port ?? 22}::${t.remoteProfile ?? ''}`

/** What makes two entries the same backend: the URL, or the SSH target. */
export function dialIdentity(entry: Entry): string | null {
  if (entry.kind === 'remote' || entry.kind === 'cloud') return `url:${urlKey(entry.url)}`
  return entry.kind === 'ssh' ? `ssh:${sshKey(entry.ssh)}` : null
}

// ── reading and writing the document ───────────────────────────────────────

function parseEntry(raw: Doc, kind: Entry['kind'], id: ConnectionId, label: string): Entry | string {
  const rest = omit(raw, MODELED_ENTRY)
  if (kind === 'local') return { kind, id, label, rest }
  if (kind === 'ssh') {
    const ssh = parseSsh(raw)
    return ssh === null ? 'entry-missing-ssh-host' : { kind, id, label, rest: sshRest(raw, rest), ssh }
  }
  const url = str(raw['url'])
  if (url === '') return 'entry-missing-url'
  const token = isObject(raw['token']) ? raw['token'] : null
  // A cloud machine signs in through Hermes Cloud and never keeps a pasted token.
  const authMode = (kind === 'cloud' && token === null) || raw['authMode'] === 'oauth' ? 'oauth' : 'token'
  return { kind, id, label, rest, url, authMode, token }
}

// An SSH entry's old reuse token belongs to the remote lifecycle this build does not run; kept as is.
const sshRest = (raw: Doc, rest: Doc): Doc =>
  raw['token'] === undefined ? rest : { ...rest, token: raw['token'] }

/** Any JSON into a registry that keeps the rules; nothing the user saved is dropped. */
export function parseRegistry(raw: unknown): Registry {
  const doc: Doc = isObject(raw) ? raw : {}
  const quarantined: Doc[] = []
  const quarantine = (reason: string, entry: unknown): void => {
    if (quarantined.length < QUARANTINE_CAP) quarantined.push({ reason, entry })
  }
  for (const item of listOf(doc['quarantined'])) {
    if (isObject(item) && 'entry' in item) quarantine(str(item['reason']) || 'unknown', item['entry'])
  }
  const connections: Entry[] = []
  const labels: string[] = []
  const ids = new Set<string>()
  for (const item of listOf(doc['connections'])) {
    if (item === null || item === undefined || item === false || item === '') continue
    if (!isObject(item)) {
      quarantine('entry-malformed', item)
      continue
    }
    const kind = item['kind']
    if (kind !== 'local' && kind !== 'remote' && kind !== 'cloud' && kind !== 'ssh') {
      quarantine('entry-unrecognized-kind', item)
      continue
    }
    if (kind === 'local' && ids.has(LOCAL_ID)) continue
    const derived =
      str(item['label']) ||
      (kind === 'ssh' ? str(item['host']) || 'ssh' : (hostLabel(str(item['url'])) ?? kind))
    const label = uniqueLabel(derived, labels)
    const stored = str(item['id'])
    const id =
      kind === 'local'
        ? LOCAL_ID
        : isConnectionId(stored) && stored !== LOCAL_ID && !ids.has(stored)
          ? stored
          : idForLabel(label, ids)
    const entry = parseEntry(item, kind, id, label)
    if (typeof entry === 'string') {
      quarantine(entry, item)
      continue
    }
    labels.push(label)
    ids.add(id)
    connections.push(entry)
  }
  if (!ids.has(LOCAL_ID)) {
    connections.unshift({
      kind: 'local',
      id: LOCAL_ID,
      label: uniqueLabel(DEFAULT_LOCAL_LABEL, labels),
      rest: {},
    })
  }
  const known = (value: unknown): ConnectionId | null => {
    const trimmed = str(value)
    return isConnectionId(trimmed) && ids.has(trimmed) ? trimmed : null
  }
  const primary = known(doc['primary']) ?? LOCAL_ID
  return {
    primary,
    lastUsed: known(doc['lastUsed']) ?? primary,
    connections,
    quarantined,
    rest: omit(doc, MODELED_DOC),
  }
}

export function encodeEntry(entry: Entry): Doc {
  const head = { id: entry.id, kind: entry.kind, label: entry.label }
  if (entry.kind === 'local') return { ...head, ...entry.rest }
  if (entry.kind === 'ssh') {
    const { host, user, port, keyPath, remoteHermesPath, remoteProfile } = entry.ssh
    const fields = { host, user, port, keyPath, remoteHermesPath, remoteProfile }
    return {
      ...head,
      ...Object.fromEntries(Object.entries(fields).filter(([, v]) => v !== null)),
      ...entry.rest,
    }
  }
  return {
    ...head,
    url: entry.url,
    authMode: entry.authMode,
    ...(entry.token === null ? {} : { token: entry.token }),
    ...entry.rest,
  }
}

export function encodeRegistry(registry: Registry): Doc {
  return {
    ...registry.rest,
    version: 2,
    primary: registry.primary,
    launchMode: registry.rest['launchMode'] === 'last-used' ? 'last-used' : 'primary',
    lastUsed: registry.lastUsed,
    connections: registry.connections.map(encodeEntry),
    ...(registry.quarantined.length > 0 ? { quarantined: registry.quarantined } : {}),
  }
}

export const findEntry = (registry: Registry, id: string): Entry | undefined =>
  registry.connections.find(entry => entry.id === id)

// ── changes ─────────────────────────────────────────────────────────────────

/** What the renderer sends to create or edit a connection (already schema-checked). */
export interface SaveInput {
  readonly id?: string
  readonly kind: Entry['kind']
  readonly label: string
  readonly url?: string
  readonly authMode?: 'token' | 'oauth'
  readonly token?: string
  readonly headers?: readonly HeaderEdit[]
  readonly host?: string
  readonly user?: string
  readonly port?: number
  readonly keyPath?: string
  readonly remoteHermesPath?: string
  readonly remoteProfile?: string
}

const plain = (value: string): Doc => ({ encoding: 'plain', value })
const CLOUD_LINK = new Set(['cloudAccountId', 'cloudMachineId', 'autoDiscovered'])

/** Creates or edits one entry. Fields an edit leaves out keep their stored value. */
export function saveEntry(registry: Registry, input: SaveInput): { registry: Registry; id: ConnectionId } {
  const label = input.label.trim()
  if (label === '') throw new Refusal('Every connection needs a name, like "Homelab" or "Work laptop".')
  if (label.length > LABEL_MAX) throw new Refusal(`Connection names are at most ${LABEL_MAX} characters.`)
  if (input.kind !== 'local' && input.id === LOCAL_ID)
    throw new Refusal('The id "local" is reserved for this device.')
  const id =
    input.kind === 'local'
      ? LOCAL_ID
      : input.id !== undefined && isConnectionId(input.id)
        ? input.id
        : idForLabel(
            label,
            registry.connections.map(c => c.id),
          )
  const clash = registry.connections.find(c => c.id !== id && labelKey(c.label) === labelKey(label))
  if (clash !== undefined)
    throw new Refusal(`A connection named "${clash.label}" already exists. Names must be unique.`)
  const stored = findEntry(registry, id)
  const existing = stored?.kind === input.kind ? stored : undefined
  const entry = buildEntry(input, id, label, existing)
  const twin = registry.connections.find(c => c.id !== id && dialIdentity(c) === dialIdentity(entry))
  if (twin !== undefined && entry.kind !== 'local')
    throw new Refusal(
      `A connection to this ${entry.kind === 'ssh' ? 'SSH host' : 'gateway URL'} already exists ("${twin.label}").`,
    )
  const connections =
    stored === undefined
      ? [...registry.connections, entry]
      : registry.connections.map(c => (c.id === id ? entry : c))
  return { registry: { ...registry, connections }, id }
}

function buildEntry(input: SaveInput, id: ConnectionId, label: string, existing: Entry | undefined): Entry {
  const rest = existing?.rest ?? {}
  if (input.kind === 'local') return { kind: 'local', id, label, rest }
  if (input.kind === 'ssh') {
    const before = existing?.kind === 'ssh' ? existing.ssh : null
    // The editor shows one `user@host:port` field: a new host string decides user and port.
    const hostGiven = input.host !== undefined && input.host.trim() !== ''
    const pick = (field: 'keyPath' | 'remoteHermesPath' | 'remoteProfile'): string | null =>
      input[field] ?? before?.[field] ?? null
    const ssh = parseSsh({
      host: hostGiven ? input.host : (before?.host ?? ''),
      user: input.user ?? (hostGiven ? '' : (before?.user ?? '')),
      port: input.port ?? (hostGiven ? '' : (before?.port ?? '')),
      keyPath: pick('keyPath'),
      remoteHermesPath: pick('remoteHermesPath'),
      remoteProfile: pick('remoteProfile'),
    })
    if (ssh === null) throw new Refusal('SSH connections need a host.')
    if (input.remoteProfile?.trim() && !isProfileId(input.remoteProfile.trim()))
      throw new Refusal('Enter a profile name using lowercase letters, numbers, dashes and underscores.')
    return { kind: 'ssh', id, label, rest, ssh }
  }
  const before = existing?.kind === 'remote' || existing?.kind === 'cloud' ? existing : null
  const url = normalizeUrl(input.url ?? before?.url ?? '')
  const authMode = input.kind === 'cloud' ? 'oauth' : (input.authMode ?? before?.authMode ?? 'token')
  const typed = input.token?.trim() ?? ''
  // A saved credential belongs to the exact endpoint, including its case-sensitive path prefix.
  const same = before !== null && normalizeUrl(before.url) === url
  const token = authMode === 'oauth' ? null : typed !== '' ? plain(typed) : same ? before.token : null
  if (authMode === 'token' && token === null) throw new Refusal('Remote gateway session token is required.')
  // Cloud machine ids name the machine at this address; a new address is another machine.
  let keptRest =
    before !== null && !same ? omit(rest, new Set([...CLOUD_LINK, 'headers', 'ownerTokens'])) : rest
  if (input.headers !== undefined) {
    try {
      const headers = editHeaders(keptRest['headers'], input.headers)
      keptRest = Object.keys(headers).length ? { ...keptRest, headers } : omit(keptRest, new Set(['headers']))
    } catch (error) {
      throw new Refusal(error instanceof Error ? error.message : 'Invalid gateway headers.')
    }
  }
  return { kind: input.kind, id, label, rest: keptRest, url, authMode, token }
}

/** Removes one entry; this device cannot be removed. The primary falls back to this device. */
export function removeEntry(registry: Registry, id: string): Registry {
  const target = findEntry(registry, id)
  if (target === undefined) return registry
  if (target.kind === 'local') throw new Refusal('This device cannot be removed.')
  const primary = registry.primary === id ? LOCAL_ID : registry.primary
  return {
    ...registry,
    primary,
    lastUsed: registry.lastUsed === id ? primary : registry.lastUsed,
    connections: registry.connections.filter(c => c.id !== id),
  }
}

export function setPrimary(registry: Registry, id: string): Registry {
  const target = findEntry(registry, id)
  if (target === undefined) throw new Refusal('That connection is no longer saved.')
  return { ...registry, primary: target.id }
}
