/**
 * `ui-preferences.json`: `{"version": 1, "generation", "revision", "values": {key: string}}` at
 * the root Hermes home (through symlinks, as the Python writer resolves it), changed under the
 * shared-file lock (`shared-file.ts`). Each change is per key, compare-and-set against the value
 * the window last saw (`ipc/features/preferences.ts`). Changes made by anyone else (another
 * window goes through here; the web app writes the file) are noticed by polling the file's
 * revision and pushed to every window.
 */

import { randomBytes } from 'node:crypto'
import { realpathSync, unwatchFile, watchFile } from 'node:fs'
import { join, resolve } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { HandlersOf, PreferencesSnapshot, PreferencesWritten } from '@hermes/desktop-ipc'
import type { preferencesChannels } from '../ipc/features/preferences.ts'
import { readDoc, replaceDoc, withLock } from './shared-file.ts'
import type { DocRead } from './shared-file.ts'
import { rebase } from './preferences-merge.ts'

export const PREFERENCES_FILE = 'ui-preferences.json'
const SHELL_CHOICE = 'hermes.desktop.agentShell.v1'
const MAX_KEYS = 512
const MAX_VALUE_CHARS = 256 * 1024
const MAX_TOTAL_CHARS = 2 * 1024 * 1024
const POLL_MS = 1500

export interface Change {
  readonly key: string
  readonly value: string | null
  /** The value the writer last saw, to rebase onto what is stored; absent sets the value outright. */
  readonly base?: string | null
  /** Reject the whole write if another window changed this value while it was under review. */
  readonly expected?: string | null
}

const EMPTY: PreferencesSnapshot = { generation: '', revision: 0, values: {} }

export function preferencesPath(rootHome: string): string {
  let root: string
  try {
    root = realpathSync.native(rootHome)
  } catch {
    root = resolve(rootHome)
  }
  return join(root, PREFERENCES_FILE)
}

function snapshotOf(read: DocRead): PreferencesSnapshot {
  if (read.doc === null) return EMPTY
  const { generation, revision, values } = read.doc
  const strings = new Map<string, string>()
  if (s.isRecord(values)) {
    for (const [key, value] of Object.entries(values)) if (typeof value === 'string') strings.set(key, value)
  }
  return {
    generation: typeof generation === 'string' ? generation : '',
    revision: typeof revision === 'number' && Number.isInteger(revision) ? revision : 0,
    values: Object.fromEntries(strings),
  }
}

/** Applies `changes` to `current`; pure, so the property tests can model it. */
export function applyChanges(
  current: Readonly<Record<string, string>>,
  changes: readonly Change[],
  seed: boolean,
): Record<string, string> {
  const values: Record<string, string> = { ...current }
  for (const { key, value: wanted, base, expected } of changes) {
    const now = Object.hasOwn(values, key) ? (values[key] ?? null) : null
    if (expected !== undefined && now !== expected)
      throw new Error('This setting changed in another window. Review the current value and retry.')
    if (seed) {
      if (wanted !== null && now === null) values[key] = wanted
      continue
    }
    const value = base === undefined ? wanted : rebase(base, now, wanted)
    // A rebased value can outgrow what one write may set (main refuses it the same way).
    if (value !== null && value.length > MAX_VALUE_CHARS)
      throw new RangeError(`The preference ${key} would exceed its size limit.`)
    if (value === null) delete values[key]
    else values[key] = value
  }
  return values
}

const tooBig = (values: Readonly<Record<string, string>>): boolean =>
  Object.keys(values).length > MAX_KEYS ||
  Object.entries(values).reduce((sum, [k, v]) => sum + k.length + v.length, 0) > MAX_TOTAL_CHARS

export class Preferences {
  readonly path: string
  #last: PreferencesSnapshot = EMPTY

  constructor(rootHome: string) {
    this.path = preferencesPath(rootHome)
  }

  /** Retire a saved Classic rollback. Recheck after taking the shared lock, and keep
   * unknown fields intact, including values a newer app stores in a different format. */
  async migrateShell(): Promise<void> {
    const legacy = () => {
      const current = readDoc(this.path)
      const doc = current.doc
      if (!doc) return
      const { version, values } = doc
      if (version !== 1 || !s.isRecord(values) || values[SHELL_CHOICE] !== 'false') return
      return { doc, values, revision: snapshotOf(current).revision }
    }
    if (!legacy()) return
    await withLock(this.path, stillOurs => {
      const prior = legacy()
      if (!prior) return
      const values = { ...prior.values, [SHELL_CHOICE]: 'true' }
      replaceDoc(this.path, { ...prior.doc, revision: prior.revision + 1, values }, false, stillOurs)
    })
  }

  read(): Promise<PreferencesSnapshot> {
    try {
      this.#last = snapshotOf(readDoc(this.path))
      return Promise.resolve(this.#last)
    } catch (error) {
      return Promise.reject(error instanceof Error ? error : new Error(String(error)))
    }
  }

  async write(changes: readonly Change[], seed = false): Promise<PreferencesWritten> {
    const written = await withLock(this.path, stillOurs => {
      const current = readDoc(this.path)
      const before = snapshotOf(current)
      const values = applyChanges(before.values, changes, seed)
      if (tooBig(values)) throw new RangeError('The preferences would exceed their size limit.')
      // Nothing to store: an unchanged store, or an empty write where there is no store (main does
      // not create the file, nor replace an unreadable one, for that).
      const empty = Object.keys(values).length === 0
      if ((current.doc !== null || empty) && JSON.stringify(values) === JSON.stringify(before.values)) {
        return { snapshot: before, changed: false }
      }
      // A store that was missing or unreadable starts a new generation every window rejoins.
      const generation =
        current.doc !== null && before.generation !== '' ? before.generation : randomBytes(8).toString('hex')
      const snapshot = { generation, revision: before.revision + 1, values }
      replaceDoc(this.path, { ...current.doc, version: 1, ...snapshot }, current.corrupt, stillOurs)
      return { snapshot, changed: true }
    })
    this.#last = written.snapshot
    return written
  }

  /** Calls `listener` when the file's revision or generation changes behind our back. */
  watch(listener: (snapshot: PreferencesSnapshot) => void): () => void {
    const poll = async (): Promise<void> => {
      const changed = await this.#changed()
      if (changed !== null) listener(changed)
    }
    const listen = (): void => void poll()
    watchFile(this.path, { interval: POLL_MS, persistent: false }, listen)
    return () => unwatchFile(this.path, listen)
  }

  async #changed(): Promise<PreferencesSnapshot | null> {
    const seen = this.#last
    const next = await this.read().catch(() => seen)
    return next.revision !== seen.revision || next.generation !== seen.generation ? next : null
  }
}

export function preferencesHandlers(
  preferences: Preferences,
  changed: (snapshot: PreferencesSnapshot) => void,
): HandlersOf<typeof preferencesChannels> {
  return {
    'prefs.read': () => preferences.read(),
    'prefs.write': async ({ changes, seed }) => {
      const written = await preferences.write(changes, seed ?? false)
      changed(written.snapshot)
      return written
    },
  }
}
