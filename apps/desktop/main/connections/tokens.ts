/**
 * OAuth sign-ins: `gateway-connection-tokens.json` beside the list, written by the Python twin
 * too, under the same lock protocol (`files.ts`):
 *
 *   {version: 1, revision, tokens: {<connection id>: TokenSet & {baseUrl}},
 *    unbound: {<base url>: TokenSet}, undecrypted: {<base url>: envelope}}
 *
 * A connection's set is bound to the URL that issued it and is handed out only while the entry
 * still names that URL. `unbound` holds a sign-in no saved entry names (the Hermes Cloud session,
 * keyed by the portal URL, or a sign-in before the entry was saved).
 *
 * A refresh token is single-use, so it reaches the token endpoint at most once
 * (formal/oauth_refresh, AtMostOnePost): the lock spans the re-read, the POST and the commit, and
 * an intent record (`refreshing`) is written before the POST. A later refresher that finds the
 * record for the same token knows the POST may have spent it, and asks for a new sign-in instead
 * of sending it again.
 */

import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import type { Doc, LockTiming } from '../shared-file.ts'
import { isObject, LOCK_TIMING, readDoc, replaceDoc, revisionOf, withLock } from '../shared-file.ts'
import type { Decrypt, LegacyTokens, TokenSet } from './legacy.ts'
import { openSignIn, parseTokenSet } from './legacy.ts'
import type { ConnectionId, Registry } from './registry.ts'
import { normalizeUrl } from './registry.ts'
import { errorMessage } from '../errors.ts'
import { textOf } from '../json-file.ts'

/** Whose sign-in: a saved connection (bound to its URL), or a URL alone. */
export interface TokenKey {
  readonly id: ConnectionId | null
  readonly url: string
}

interface TokensDoc {
  readonly revision: number
  readonly tokens: Record<string, Doc>
  readonly unbound: Record<string, Doc>
  readonly undecrypted: Record<string, Doc>
  readonly rest: Doc
}

/** A refresh that cannot happen: the user must sign in again. */
export class SignInAgain extends Error {}

const section = (doc: Doc | null, key: string): Record<string, Doc> => {
  const value = doc?.[key]
  const docs = new Map<string, Doc>()
  if (isObject(value))
    for (const [name, item] of Object.entries(value)) if (isObject(item)) docs.set(name, item)
  return Object.fromEntries(docs)
}

const parseDoc = (doc: Doc | null): TokensDoc => ({
  revision: revisionOf(doc),
  tokens: section(doc, 'tokens'),
  unbound: section(doc, 'unbound'),
  undecrypted: section(doc, 'undecrypted'),
  rest:
    doc === null
      ? {}
      : Object.fromEntries(
          Object.entries(doc).filter(
            ([k]) => !['version', 'revision', 'tokens', 'unbound', 'undecrypted'].includes(k),
          ),
        ),
})

const encodeDoc = (doc: TokensDoc): Doc => ({
  ...doc.rest,
  version: 1,
  revision: doc.revision + 1,
  tokens: doc.tokens,
  unbound: doc.unbound,
  undecrypted: doc.undecrypted,
})

const urlKey = (url: string): string | null => {
  try {
    return normalizeUrl(url)
  } catch {
    return null
  }
}

const fingerprint = (refreshToken: string): string =>
  createHash('sha256').update(refreshToken).digest('hex').slice(0, 32)

/** A URL-keyed legacy sign-in can only be restored to the portal or one unambiguous
 * saved OAuth gateway. Do not revive removed entries or replace newer credentials. */
function pending(doc: TokensDoc, registry: Registry, portal: string) {
  const candidates = new Map<string, { key: TokenKey; envelope: Doc }>()
  const byUrl = new Map<string, number>()
  for (const raw of Object.keys(doc.undecrypted)) {
    const url = urlKey(raw)
    if (url) byUrl.set(url, (byUrl.get(url) ?? 0) + 1)
  }
  for (const [name, envelope] of Object.entries(doc.undecrypted)) {
    if (envelope['encoding'] !== 'safeStorage') continue
    const url = urlKey(name)
    if (!url || byUrl.get(url) !== 1) continue
    const matches = registry.connections.filter(
      row => row.kind === 'remote' && row.authMode === 'oauth' && urlKey(row.url) === url,
    )
    const isPortal = url === urlKey(portal)
    if (isPortal ? matches.length !== 0 : matches.length !== 1) continue
    const key = { id: matches[0]?.id ?? null, url }
    if ((key.id !== null && doc.tokens[key.id]) || Object.keys(doc.unbound).some(raw => urlKey(raw) === url))
      continue
    candidates.set(name, { key, envelope })
  }
  return candidates
}

/** Where `key`'s set lives in the doc, and the raw record. */
function locate(
  doc: TokensDoc,
  key: TokenKey,
): { where: 'tokens' | 'unbound'; name: string; raw: Doc } | null {
  const url = urlKey(key.url)
  if (url === null) return null
  const bound = key.id === null ? undefined : doc.tokens[key.id]
  if (key.id !== null && bound !== undefined && urlKey(textOf(bound['baseUrl'])) === url)
    return { where: 'tokens', name: key.id, raw: bound }
  const loose = doc.unbound[url] ?? doc.unbound[key.url]
  if (loose !== undefined)
    return { where: 'unbound', name: doc.unbound[url] === undefined ? key.url : url, raw: loose }
  return null
}

export class TokenStore {
  readonly file: string
  readonly #timing: LockTiming

  constructor(file: string, timing: LockTiming = LOCK_TIMING) {
    this.file = file
    this.#timing = timing
  }

  /** The stored set for `key`, or null. Lock-free: writes land by rename. */
  get(key: TokenKey): TokenSet | null {
    const found = locate(parseDoc(this.#readOrNull()), key)
    return found === null ? null : parseTokenSet(found.raw)
  }

  hasLockedSignIn(registry: Registry, portal: string): boolean {
    return pending(parseDoc(this.#readOrNull()), registry, portal).size > 0
  }

  /** Prompt before either file lock. The caller holds the registry stable during the commit.
   * A sign-in, sign-out or refresh by a peer while the keychain was open wins. */
  prepareRecovery(registry: Registry, portal: string, decrypt: Decrypt) {
    const candidates = pending(parseDoc(this.#readOrNull()), registry, portal)
    const opened = new Map<string, TokenSet>()
    for (const [name, { envelope }] of candidates) {
      const set = openSignIn(envelope, decrypt)
      if (set) opened.set(name, set)
    }
    return async (ownsRegistry: () => boolean) => {
      const recovered = new Set<ConnectionId | null>()
      if (!opened.size) return recovered
      await this.#change(doc => {
        if (!ownsRegistry()) throw new Error('The connection list changed during recovery.')
        const current = pending(doc, registry, portal)
        for (const [name, set] of opened) {
          const row = current.get(name)
          if (!row || JSON.stringify(row.envelope) !== JSON.stringify(candidates.get(name)?.envelope))
            continue
          const { id, url } = row.key
          if (id === null) doc.unbound[url] = { ...set }
          else doc.tokens[id] = { ...set, baseUrl: url }
          delete doc.undecrypted[name]
          recovered.add(id)
        }
      })
      return recovered
    }
  }

  async put(key: TokenKey, set: TokenSet): Promise<void> {
    const url = urlKey(key.url)
    if (url === null) throw new Error(`not a gateway URL: ${key.url}`)
    await this.#change(doc => {
      delete doc.unbound[url]
      delete doc.undecrypted[url]
      if (key.id === null) doc.unbound[url] = { ...set }
      else doc.tokens[key.id] = { ...set, baseUrl: url }
    })
  }

  async drop(key: TokenKey): Promise<void> {
    await this.#change(doc => {
      const found = locate(doc, key)
      if (found !== null) delete doc[found.where][found.name]
    })
  }

  /** Forgets the sign-ins of entries that were removed or re-pointed. */
  async dropIds(ids: readonly string[]): Promise<void> {
    if (ids.length === 0 || !existsSync(this.file)) return
    await this.#change(doc => {
      for (const id of ids) delete doc.tokens[id]
    })
  }

  /**
   * A usable set for `key`: the stored one while it is fresh, else a rotated one. `rotate` is the
   * token endpoint call; it runs at most once per refresh token, under the lock. Throws
   * `SignInAgain` when there is no set, no refresh token, or the endpoint refused it.
   */
  async fresh(
    key: TokenKey,
    stale: (set: TokenSet) => boolean,
    rotate: (set: TokenSet) => Promise<TokenSet>,
  ): Promise<TokenSet> {
    const current = this.get(key)
    if (current === null) throw new SignInAgain('Not signed in.')
    if (!stale(current)) return current
    return withLock(
      this.file,
      async stillOurs => {
        const read = readDoc(this.file)
        const doc = parseDoc(read.doc)
        const found = locate(doc, key)
        const set = found === null ? null : parseTokenSet(found.raw)
        if (found === null || set === null) throw new SignInAgain('Not signed in.')
        if (!stale(set)) return set // another process rotated it meanwhile
        const mark = fingerprint(set.refreshToken)
        if (set.refreshToken === '' || found.raw['refreshing'] === mark) {
          delete doc[found.where][found.name]
          replaceDoc(this.file, encodeDoc(doc), read.corrupt, stillOurs)
          throw new SignInAgain('The sign-in expired; sign in again.')
        }
        doc[found.where][found.name] = { ...found.raw, refreshing: mark }
        replaceDoc(this.file, encodeDoc(doc), read.corrupt, stillOurs)
        let next: TokenSet
        try {
          next = await rotate(set)
        } catch (error) {
          // The POST went out: whatever it did to the token, it is not sent again.
          throw new SignInAgain(`The sign-in could not be renewed: ${errorMessage(error)}`, {
            cause: error,
          })
        }
        const after = parseDoc(readDoc(this.file).doc)
        const base = found.where === 'tokens' ? { baseUrl: found.raw['baseUrl'] } : {}
        after[found.where][found.name] = { ...next, ...base }
        replaceDoc(this.file, encodeDoc(after), false, stillOurs)
        return next
      },
      this.#timing,
    )
  }

  /** The old user-data sign-ins, bound to the entry naming their URL; never over an existing one. */
  async importLegacy(legacy: LegacyTokens, registry: Registry): Promise<number> {
    let imported = 0
    const idFor = (url: string): ConnectionId | null =>
      registry.connections.find(
        c =>
          (c.kind === 'remote' || c.kind === 'cloud') &&
          urlKey(c.url) !== null &&
          urlKey(c.url) === urlKey(url),
      )?.id ?? null
    if (Object.keys(legacy.sets).length + Object.keys(legacy.sealed).length === 0) return 0
    await this.#change(doc => {
      for (const [url, set] of Object.entries(legacy.sets)) {
        const id = idFor(url)
        if ((id !== null && doc.tokens[id] !== undefined) || doc.unbound[url] !== undefined) continue
        if (id === null) doc.unbound[url] = { ...set }
        else doc.tokens[id] = { ...set, baseUrl: urlKey(url) }
        imported += 1
      }
      for (const [url, envelope] of Object.entries(legacy.sealed)) {
        if (doc.undecrypted[url] !== undefined || doc.unbound[url] !== undefined) continue
        doc.undecrypted[url] = envelope
        imported += 1
      }
    })
    return imported
  }

  #readOrNull(): Doc | null {
    try {
      return readDoc(this.file).doc
    } catch {
      return null
    }
  }

  async #change(apply: (doc: TokensDoc) => void): Promise<void> {
    await withLock(
      this.file,
      stillOurs => {
        const read = readDoc(this.file)
        const doc = parseDoc(read.doc)
        const before = JSON.stringify(encodeDoc(doc))
        apply(doc)
        if (JSON.stringify(encodeDoc(doc)) !== before)
          replaceDoc(this.file, encodeDoc(doc), read.corrupt, stillOurs)
      },
      this.#timing,
    )
  }
}
