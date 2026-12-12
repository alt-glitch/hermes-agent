/**
 * The machine's one saved-connections list: `<root>/gateway-connections.json`, beside
 * `ui-preferences.json` (root = the root Hermes home through symlinks), shared with the Python
 * writer and the Web app, plus its tokens file (`tokens.ts`).
 *
 * The document is the v2 registry plus `revision`, `importedFrom` (the user-data dirs already
 * merged in, by real path) and `importNotices`. Every change is one read-modify-write under the
 * file lock: the change is applied to the list as it is on disk at that moment, so a save made
 * by another process meanwhile is never overwritten. The first read on a user-data dir not yet in
 * `importedFrom` merges the old builds' files into it once (`legacy.ts`); later reads never look
 * at them again, so a connection removed here stays removed.
 */

import { realpathSync, unwatchFile, watchFile } from 'node:fs'
import { join, resolve } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { Doc, LockTiming } from '../shared-file.ts'
import { isObject, LOCK_TIMING, readDoc, replaceDoc, revisionOf, stampOf, withLock } from '../shared-file.ts'
import type { Decrypt, Notice } from './legacy.ts'
import { mergeRegistries, openSecrets, readLegacyRegistry, readLegacyTokens } from './legacy.ts'
import type { Registry } from './registry.ts'
import { encodeRegistry, parseRegistry, Refusal } from './registry.ts'
import { TokenStore } from './tokens.ts'
import { errorMessage } from '../errors.ts'

export const CONNECTIONS_FILE = 'gateway-connections.json'
export const TOKENS_FILE = 'gateway-connection-tokens.json'
const WATCH_INTERVAL_MS = 1500
const NOTICES: s.Schema<readonly Notice[]> = s.someOf(
  s.looseObject({ connectionId: s.string(), field: s.string(), reason: s.string() }),
)

export interface StoreDeps {
  /** The machine root: the root Hermes home. */
  readonly root: string
  readonly userData: string
  readonly decrypt: Decrypt
  readonly log: (message: string) => void
  readonly timing?: LockTiming
}

const realpath = (path: string): string => {
  try {
    return realpathSync.native(path)
  } catch {
    return resolve(path)
  }
}

export class ConnectionStore {
  readonly file: string
  readonly tokens: TokenStore
  readonly #deps: StoreDeps
  readonly #userDataKey: string
  readonly #timing: LockTiming
  #cache: {
    readonly registry: Registry
    readonly stamp: string
    readonly notices: readonly Notice[]
  } | null = null

  constructor(deps: StoreDeps) {
    const root = realpath(deps.root)
    this.file = join(root, CONNECTIONS_FILE)
    this.#timing = deps.timing ?? LOCK_TIMING
    this.tokens = new TokenStore(join(root, TOKENS_FILE), this.#timing)
    this.#deps = deps
    this.#userDataKey = realpath(deps.userData)
  }

  /** The list as it is on disk now (cached until the file changes). Never throws. */
  async read(): Promise<Registry> {
    try {
      return await this.#readFresh()
    } catch (error) {
      this.#deps.log(`connections: ${errorMessage(error)}; keeping the last known list`)
      return this.#cache?.registry ?? parseRegistry(null)
    }
  }

  /** Secrets this machine could not open and entries the list kept but cannot use. */
  notices(): readonly Notice[] {
    return this.#cache?.notices ?? []
  }

  canRecover(registry: Registry, portal: string): boolean {
    return (
      this.notices().some(n => n.reason === 'undecryptable') || this.tokens.hasLockedSignIn(registry, portal)
    )
  }

  /** Explicit retry. Keychain prompts may block for minutes, so open the snapshot first,
   * then take the locks in import order and verify that no gateway moved in the meantime. */
  async recover(portal: string) {
    await this.#readFresh()
    const before = readDoc(this.file)
    if (!before.doc || before.corrupt) throw new Error('The connection list is unavailable.')
    const registry = parseRegistry(before.doc)
    const opened = openSecrets(registry, this.#deps.decrypt)
    const commit = this.tokens.prepareRecovery(registry, portal, this.#deps.decrypt)
    return withLock(
      this.file,
      async stillOurs => {
        const { doc, corrupt } = readDoc(this.file)
        if (corrupt || !doc || JSON.stringify(doc) !== JSON.stringify(before.doc)) {
          throw new Error('The connection list changed during recovery.')
        }
        const recovered = await commit(stillOurs)
        const next =
          JSON.stringify(opened.registry) === JSON.stringify(registry)
            ? this.#remember(registry, doc)
            : this.#land(doc, false, stillOurs, opened.registry)
        return { registry: next, recovered }
      },
      this.#timing,
    )
  }

  /**
   * Applies `change` to the list as it is on disk, under the lock, and writes the result.
   * Throws what `change` throws (a `Refusal`), or `StoreBusy` / a read error: nothing is written.
   */
  async update(
    change: (registry: Registry) => Registry,
    mode: 'edit' | 'repair' = 'edit',
  ): Promise<Registry> {
    // A credential repair already has a saved target. If another writer
    // replaces the document, validation must never re-import old credentials.
    if (mode === 'edit') await this.#readFresh()
    const { registry, gone } = await withLock(
      this.file,
      stillOurs => {
        const { doc, corrupt } = readDoc(this.file)
        if (mode === 'repair' && (corrupt || !doc || !this.#imported(doc)))
          throw new Refusal('The connection list changed. Check the active gateway again.')
        const before = parseRegistry(doc)
        const after = change(before)
        if (after === before) return { registry: before, gone: [] }
        return { registry: this.#land(doc, corrupt, stillOurs, after), gone: signInsGone(before, after) }
      },
      this.#timing,
    )
    await this.tokens.dropIds(gone)
    return registry
  }

  /** Calls `onChange` with the list whenever another writer changes the file. */
  watch(onChange: (registry: Registry) => void): () => void {
    const listener = (): void => {
      const known = this.#cache?.stamp
      if (stampOf(this.file) === known) return
      void this.read().then(onChange)
    }
    watchFile(this.file, { interval: WATCH_INTERVAL_MS, persistent: false }, listener)
    return () => unwatchFile(this.file, listener)
  }

  async #readFresh(): Promise<Registry> {
    const stamp = stampOf(this.file)
    if (this.#cache !== null && this.#cache.stamp === stamp) return this.#cache.registry
    const { doc } = readDoc(this.file)
    if (!this.#imported(doc)) return this.#import()
    return this.#remember(parseRegistry(doc), doc)
  }

  #imported(doc: Doc | null): boolean {
    const from = doc?.['importedFrom']
    return isObject(from) && from[this.#userDataKey] !== undefined
  }

  async #import(): Promise<Registry> {
    // Opening keychain-sealed secrets can prompt; it happens before the lock is taken.
    const legacy = readLegacyRegistry(this.#deps.userData, this.#deps.decrypt)
    const legacyTokens = readLegacyTokens(this.#deps.userData, this.#deps.decrypt)
    return withLock(
      this.file,
      async stillOurs => {
        const { doc, corrupt } = readDoc(this.file)
        if (this.#imported(doc)) return this.#remember(parseRegistry(doc), doc)
        const merged = doc === null ? legacy.registry : mergeRegistries(parseRegistry(doc), legacy.registry)
        const signIns = await this.tokens.importLegacy(legacyTokens, merged)
        this.#deps.log(
          `connections: imported ${legacy.registry.connections.length - 1} connection(s) and ${signIns} sign-in(s) from ${this.#userDataKey}`,
        )
        return this.#land(doc, corrupt, stillOurs, merged, { [this.#userDataKey]: { at: Date.now() } })
      },
      this.#timing,
    )
  }

  #land(
    doc: Doc | null,
    corrupt: boolean,
    stillOurs: () => boolean,
    registry: Registry,
    imported: Doc = {},
  ): Registry {
    // Recompute notices without prompting on a routine edit or while holding the file lock.
    const opened = openSecrets(registry, () => '')
    const notices = [...opened.notices, ...quarantineNotices(opened.registry)]
    const from = isObject(doc?.['importedFrom']) ? doc['importedFrom'] : {}
    const { importNotices: _old, ...rest } = encodeRegistry(opened.registry)
    const written: Doc = {
      ...rest,
      revision: revisionOf(doc) + 1,
      importedFrom: { ...from, ...imported },
      ...(opened.notices.length > 0 ? { importNotices: opened.notices } : {}),
    }
    replaceDoc(this.file, written, corrupt, stillOurs)
    return this.#remember(opened.registry, written, notices)
  }

  #remember(registry: Registry, doc: Doc | null, notices?: readonly Notice[]): Registry {
    const read = NOTICES.parse(doc?.['importNotices'])
    const stored = read.ok ? read.value : []
    this.#cache = {
      registry,
      stamp: stampOf(this.file),
      notices: notices ?? [...stored, ...quarantineNotices(registry)],
    }
    return registry
  }
}

const quarantineNotices = (registry: Registry): Notice[] =>
  registry.quarantined.map(item => ({
    connectionId:
      isObject(item['entry']) && typeof item['entry']['label'] === 'string' ? item['entry']['label'] : '',
    field: 'entry',
    reason: String(item['reason']),
  }))

/** The ids whose sign-in no longer belongs to them: removed, or pointed at another URL or auth. */
function signInsGone(before: Registry, after: Registry): string[] {
  const now = new Map(after.connections.map(c => [c.id, c]))
  return before.connections
    .filter(c => {
      const next = now.get(c.id)
      if (next === undefined) return true
      if (c.kind !== 'remote' && c.kind !== 'cloud') return false
      return next.kind !== c.kind || next.url !== c.url || next.authMode !== c.authMode
    })
    .map(c => c.id)
}
