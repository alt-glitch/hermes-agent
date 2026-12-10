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
import type { HandlersOf, PreferencesSnapshot, PreferencesWritten } from '@hermes/desktop-ipc'
import type { preferencesChannels } from '../ipc/features/preferences.ts'
import { changeShared, readShared } from './shared-file.ts'
import type { Read } from './shared-file.ts'

export const PREFERENCES_FILE = 'ui-preferences.json'
const MAX_KEYS = 512
const MAX_TOTAL_CHARS = 2 * 1024 * 1024
const POLL_MS = 1500

export interface Change {
  readonly key: string
  readonly value: string | null
  /** The value the writer last saw; absent sets the value whatever it is now. */
  readonly base?: string | null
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

function snapshotOf(read: Read): PreferencesSnapshot {
  if (read.kind !== 'document') return EMPTY
  const { generation, revision, values } = read.document
  const strings =
    typeof values === 'object' && values !== null && !Array.isArray(values)
      ? Object.fromEntries(Object.entries(values).filter(([, v]) => typeof v === 'string'))
      : {}
  return {
    generation: typeof generation === 'string' ? generation : '',
    revision: Number.isInteger(revision) ? (revision as number) : 0,
    values: strings as Record<string, string>,
  }
}

/** Applies `changes` to `current`; pure, so the property tests can model it. */
export function applyChanges(
  current: Readonly<Record<string, string>>,
  changes: readonly Change[],
  seed: boolean,
): { readonly values: Record<string, string>; readonly conflicts: string[] } {
  const values: Record<string, string> = { ...current }
  const conflicts: string[] = []
  for (const { key, value, base } of changes) {
    const now = Object.hasOwn(values, key) ? (values[key] ?? null) : null
    if (seed) {
      if (value !== null && now === null) values[key] = value
      continue
    }
    if (base !== undefined && base !== now) {
      conflicts.push(key)
      continue
    }
    if (value === null) delete values[key]
    else values[key] = value
  }
  return { values, conflicts }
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

  async read(): Promise<PreferencesSnapshot> {
    this.#last = snapshotOf(await readShared(this.path))
    return this.#last
  }

  write(changes: readonly Change[], seed = false): Promise<PreferencesWritten> {
    return changeShared(
      this.path,
      current => {
        const before = snapshotOf(current)
        const { values, conflicts } = applyChanges(before.values, changes, seed)
        if (tooBig(values)) throw new RangeError('The preferences would exceed their size limit.')
        const unchanged =
          current.kind === 'document' && JSON.stringify(values) === JSON.stringify(before.values)
        if (unchanged) return { write: null, result: { snapshot: before, conflicts, changed: false } }
        // A store that was missing or unreadable starts a new generation every window rejoins.
        const generation =
          current.kind === 'document' && before.generation !== ''
            ? before.generation
            : randomBytes(8).toString('hex')
        const snapshot = { generation, revision: before.revision + 1, values }
        const raw = current.kind === 'document' ? current.document : {}
        return { write: { ...raw, version: 1, ...snapshot }, result: { snapshot, conflicts, changed: true } }
      },
      { mode: 0o600 },
    ).then(written => {
      this.#last = written.snapshot
      return written
    })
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
