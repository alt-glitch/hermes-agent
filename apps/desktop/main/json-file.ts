/**
 * One small JSON file in the user-data dir, read once and then owned by this process.
 *
 * Every change is a read-modify-write through `update(fn)`, run one at a time in call order, so
 * two concurrent changes can never overwrite each other. Writes go to a temporary file that is
 * renamed over the old one, so a crash leaves the old or the new file, never half of one. Keys
 * this build does not know are kept as they were, so an older or newer build's data survives.
 */

import { readFileSync } from 'node:fs'
import { mkdir, rename, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'

/** The file's top-level object as it was read, before a codec has read it. */
export type Raw = JsonRecord

export interface Codec<T> {
  /** Reads the typed value from whatever the file held; garbage becomes the default. */
  readonly decode: (raw: Raw) => T
  /** The keys to write for `value`, merged over the keys already in the file; `undefined` removes one. */
  readonly encode: (value: T) => Raw
}

/** A JSON scalar as text (`5432` is `'5432'`); anything else, an object or a list, is `''`. */
export const textOf = (value: unknown): string =>
  typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' ? String(value) : ''

/** The JSON file at `path` read by `schema`, or null when it is missing, unreadable or refused. */
export function readJson<T>(path: string, schema: s.Schema<T>): T | null {
  let text: string
  try {
    text = readFileSync(path, 'utf8')
  } catch {
    return null
  }
  const parsed = s.parseJsonText(schema, text)
  return parsed.ok ? parsed.value : null
}

const readRaw = (path: string): Raw => readJson(path, s.jsonObject) ?? {}

export class JsonFile<T> {
  readonly path: string
  readonly #codec: Codec<T>
  #raw: Raw = {}
  #read: { readonly value: T } | null = null
  #queue: Promise<unknown> = Promise.resolve()
  #writes = 0

  constructor(path: string, codec: Codec<T>) {
    this.path = path
    this.#codec = codec
  }

  get(): T {
    if (this.#read === null) {
      this.#raw = readRaw(this.path)
      this.#read = { value: this.#codec.decode(this.#raw) }
    }
    return this.#read.value
  }

  /** Applies `change` to the latest value and persists it; resolves with what was written. */
  update(change: (current: T) => T): Promise<T> {
    const run = this.#queue.then(async () => {
      const current = this.get()
      const next = change(current)
      if (Object.is(next, current)) return current
      const raw = { ...this.#raw, ...this.#codec.encode(next) }
      await mkdir(dirname(this.path), { recursive: true })
      const temporary = `${this.path}.${process.pid}.${(this.#writes += 1)}.tmp`
      await writeFile(temporary, `${JSON.stringify(raw, null, 2)}\n`, 'utf8')
      await rename(temporary, this.path)
      this.#raw = raw
      this.#read = { value: next }
      return next
    })
    // A failed write must not wedge every later one behind it.
    this.#queue = run.catch(() => undefined)
    return run
  }
}
